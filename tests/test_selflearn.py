"""Fixes learnt from his retries (jarvis.selflearn, design note): a failed command
followed by one that worked for the same thing teaches "these words -> that action";
unrelated pairs, the safety tiers, unsure wakes and typed text never do; a fix he undoes
is dropped; the lane needs both hearings and brain.has_evidence. Made-up rows, temp
files and fakes only: never data/, his windows, media or Claude."""
import json
import logging
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from jarvis import selflearn as sl

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])

T0 = datetime(2026, 11, 27, 10, 0, 0)
SURE = {"stock": 0.5, "personal": 0.9, "voice": 0.6}
UNSURE = {"stock": 0.03, "personal": 0.7, "voice": 0.4}
NF_PLAY = ("media", {"action": "play", "app": "netflix"})


def at(sec: float) -> str:
    return (T0 + timedelta(seconds=sec)).strftime("%Y-%m-%d %H:%M:%S")


def ts(sec: float) -> float:
    return (T0 + timedelta(seconds=sec)).timestamp()


def row(sec, heard, tool, args=None, outcome="done", alt=None, wake=SURE, **kw):
    r = {"t": at(sec), "heard": heard, "tool": tool, "args": args or {}, "source": "model",
         "outcome": outcome}
    if wake is not None:
        r["wake"] = dict(wake)
    if alt is not None:
        r["heard_2"] = alt
    r.update(kw)
    return r


ASKED = dict(tool="ask", args={"question": "Which show?"}, outcome="asked: Which show?")


class Lane:
    """selflearn on a temp file, the clock at `now` seconds after T0."""

    def __init__(self, now: float = 3600, telegram: bool = False, cfg=None):
        self.now, self.telegram, self.cfg = now, telegram, cfg or {}

    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "learned_fixes.json"
        self.clock = mock.patch.object(sl, "clock", lambda: ts(self.now))
        self.clock.start()
        sl.enable(self.cfg, path=self.path, telegram=self.telegram)
        return self

    def __exit__(self, *exc):
        sl.disable()
        self.clock.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def feed(self, *rows, settle=True):
        for r in rows:
            sl.observe(r)
        if settle:
            sl.flush(ts(self.now))

    def fixes(self):
        return sl.store().fixes


def learnt_netflix(lane):
    lane.feed(row(0, "play Netflix.", **ASKED),
              row(10, "Hey, I have this play Netflix that was on my browser.", *NF_PLAY))


class LearnTest(unittest.TestCase):
    def test_a_rephrased_retry_teaches_a_fix(self):
        with Lane() as lane:
            learnt_netflix(lane)
            f = lane.fixes()["playnetflix"]
            self.assertEqual((f["tool"], f["args"], f["how"]), (*NF_PLAY, "rephrased"))
            data = json.loads(lane.path.read_text(encoding="utf-8"))
            self.assertIn("playnetflix", data["fixes"])
            self.assertEqual(sl.decide("Play Netflix.", "play netflix"), NF_PLAY)
            self.assertEqual(sl.LAST["via"], "exact")

    def test_a_misheard_retry_teaches_a_fix(self):
        with Lane() as lane:
            lane.feed(row(0, "OpenClod.", "ignore", outcome="ignored"),
                      row(8, "OpenCloud.", "open_app", {"name": "Claude"}))
            f = lane.fixes()["openclod"]
            self.assertEqual((f["tool"], f["args"], f["how"]),
                             ("open_app", {"name": "Claude"}, "retry"))

    def test_the_success_must_stand_the_retry_window(self):
        with Lane() as lane:
            lane.feed(row(0, "play Netflix.", **ASKED),
                      row(10, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY), settle=False)
            sl.flush(ts(25))
            self.assertEqual(lane.fixes(), {})
            sl.flush(ts(41))
            self.assertIn("playnetflix", lane.fixes())

    def test_a_correction_right_after_cancels_it(self):
        with Lane() as lane:
            lane.feed(row(0, "play Netflix.", **ASKED),
                      row(10, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY),
                      row(20, "No, play Netflix on the other tab.", *NF_PLAY))
            self.assertNotIn("playnetflix", lane.fixes())

    def test_only_within_the_window_and_unbroken(self):
        with Lane() as lane:
            lane.feed(row(0, "play Netflix.", **ASKED),
                      row(120, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY))
            self.assertEqual(lane.fixes(), {})
        with Lane() as lane:
            lane.feed(row(0, "play Netflix.", **ASKED),
                      row(40, "Pause Spotify.", "media", {"action": "pause", "app": "spotify"}),
                      row(80, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY))
            self.assertEqual(lane.fixes(), {})

    def test_numbers_become_a_template_never_another_number(self):
        with Lane() as lane:
            lane.feed(row(0, "Set pc vol to 65", "ignore", outcome="ignored"),
                      row(8, "Set pc volume to 67", "volume",
                          {"direction": "set", "level": 67}))
            f = lane.fixes()["setpcvolto#"]
            self.assertEqual((f["slot"], f["args"]["level"]), ("level", "#"))
            self.assertEqual(sl.decide("Set pc vol to 65"),
                             ("volume", {"direction": "set", "level": 65}))
            self.assertEqual(sl.decide("Set PC vol to 30."),
                             ("volume", {"direction": "set", "level": 30}))
            self.assertEqual(sl.LAST["via"], "template")

    def test_a_number_not_in_his_words_is_never_learnt(self):
        with Lane() as lane:
            lane.feed(row(0, "Move Spotify to my second screen.", "ignore", outcome="ignored"),
                      row(8, "Shift Spotify to the third monitor.", "window",
                          {"action": "move", "app": "Spotify", "monitor": 3}))
            self.assertEqual(lane.fixes(), {})

    def test_the_same_decision_failing_is_not_a_decision_fix(self):
        with Lane() as lane:
            lane.feed(row(0, "Open Spotify app.", "open_app", {"name": "Spotify"},
                          outcome="failed: couldn't start it"),
                      row(10, "Open the Spotify app.", "open_app", {"name": "Spotify"}))
            self.assertEqual(lane.fixes(), {})

    def test_answers_to_his_questions_are_not_retries(self):
        with Lane() as lane:
            lane.feed(row(0, "play Netflix.", **ASKED),
                      row(10, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY, answering="Which show?"))
            self.assertEqual(lane.fixes(), {})

    def test_both_hearings_of_the_failed_command_are_kept(self):
        with Lane() as lane:
            lane.feed(row(0, "Play Netflix.", alt="Play Netflix now.", **ASKED),
                      row(10, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY))
            self.assertIn("playnetflix", lane.fixes())

    def test_steps_logged_as_pairs_are_read(self):
        with Lane() as lane:
            steps = {"steps": [["media", {"action": "play", "app": "netflix"}],
                               ["app_control", {"app": "netflix", "action": "full_screen"}]]}
            lane.feed(row(0, "Play Netflix and full screen it.", "ignore", outcome="ignored"),
                      row(10, "Play Netflix and make it full screen.", "steps", steps))
            f = lane.fixes().get("playnetflixandfullscreenit")
            self.assertIsNotNone(f)
            self.assertEqual(f["args"]["steps"][1]["tool"], "app_control")


class NeverTest(unittest.TestCase):
    def assertNothing(self, *rows):
        with Lane() as lane:
            lane.feed(*rows)
            self.assertEqual(lane.fixes(), {}, [r["heard"] for r in rows])

    def test_unrelated_pairs(self):
        pairs = [
            (row(0, "Pause the video.", "ignore", outcome="ignored"),
             row(8, "Play the video.", "media", {"action": "play", "app": "youtube"})),
            (row(0, "Netflix is so good", "ignore", outcome="ignored"),
             row(8, "Pause Netflix.", "media", {"action": "pause", "app": "netflix"})),
            (row(0, "Shift the VLC media player to my second monitor", "ignore",
                 outcome="ignored"),
             row(8, "Pause the video.", "media", {"action": "pause", "app": "video player"})),
            (row(0, "Play the YouTube video I was watching.", **ASKED),
             row(8, "Make the video fullscreen.", "app_control",
                 {"app": "youtube", "action": "full_screen"})),
            (row(0, "Open krillion in a Brave tab.", "ignore", outcome="ignored"),
             row(8, "Open new tab in Brave", "app_control",
                 {"app": "brave", "action": "other", "keys": "ctrl+t"})),
            (row(0, "Open Think School on YouTube and play the second video.", "youtube_open",
                 {"query": "Think School"}, outcome="failed: no list"),
             row(8, "Open Think School on YouTube.", "open_app", {"name": "YouTube"})),
            (row(0, "What time is it?", "answer", {"text": "4 PM"}, outcome="answered: 4 PM"),
             row(8, "Play the agri-change video.", "youtube_play", {"query": "agri-change"})),
            (row(0, "Open things school on YouTube.", "ignore", outcome="ignored"),
             row(8, "Change the search to Think School on this tab.", "youtube_play",
                 {"query": "Think School"})),
        ]
        for a, b in pairs:
            self.assertNothing(a, b)

    def test_safety_tiers_typed_text_and_messages(self):
        self.assertNothing(
            row(0, "Delete my downloads folder.", "answer", {"text": "No."},
                outcome="answered: I'm not allowed to delete anything"),
            row(8, "Delete the downloads folder now.", "screen_task",
                {"goal": "Delete the downloads folder", "app": "File Explorer"}))
        self.assertNothing(
            row(0, "Type hello world.", "ignore", outcome="ignored"),
            row(8, "Type hello world in the box.", "type_text", {"text": "hello world"}))
        self.assertNothing(
            row(0, "Text Priya hi.", "ignore", outcome="ignored"),
            row(8, "Text Priya, Hi.", "screen_task",
                {"goal": "Text Priya", "app": "whatsapp", "message": "Hi", "to": "Priya"}))
        self.assertNothing(
            row(0, "Email Rohan I'm late.", "ignore", outcome="ignored"),
            row(8, "Write an email to Rohan that I'm late.", "email_draft",
                {"to": "Rohan", "body": "I'm late"}))
        self.assertNothing(
            row(0, "Close Spotify now.", "ignore", outcome="ignored"),
            row(8, "Close Spotify.", "close_thing", {"what": "app", "name": "Spotify"}))

    def test_what_may_never_be_an_action(self):
        self.assertIsNotNone(sl.allowed_action("wifi_connect", {"network": "x"}))
        self.assertIsNotNone(sl.allowed_action("jarvis_shutdown", {}))
        self.assertIsNotNone(sl.allowed_action("app_control", {"app": "brave",
                                                               "action": "other",
                                                               "keys": "alt+f4"}))
        self.assertIsNotNone(sl.allowed_action("second_brain_control", {"action": "clear"}))
        self.assertIsNotNone(sl.allowed_action("browser", {"op": "close", "tab_id": 3}))
        self.assertIsNotNone(sl.allowed_action("steps", {"steps": [
            {"tool": "media", "args": {"action": "pause"}},
            {"tool": "type_text", "args": {"text": "x"}}]}))
        self.assertIsNone(sl.allowed_action("app_control", {"app": "brave",
                                                            "action": "other",
                                                            "keys": "ctrl+t"}))
        self.assertIsNone(sl.allowed_action(*NF_PLAY))

    def test_unsure_wakes(self):
        self.assertNothing(row(0, "play Netflix.", wake=UNSURE, **ASKED),
                           row(10, "Hey, I have this play Netflix that was on my browser.",
                               *NF_PLAY))
        self.assertNothing(row(0, "play Netflix.", **ASKED),
                           row(10, "Hey, I have this play Netflix that was on my browser.",
                               *NF_PLAY, wake=UNSURE))

    def test_one_word_never(self):
        with Lane():
            st = sl.store()
            self.assertIsNotNone(sl.add_fix(st, "Netflix.", *NF_PLAY, "retry"))
            self.assertIsNone(sl.add_fix(st, "OpenClod.", "open_app", {"name": "Claude"},
                                         "retry"))      # a glued verb counts as two


class DropTest(unittest.TestCase):
    def used(self, lane, sec=200, outcome="done"):
        hit = sl.decide("Play Netflix.")
        self.assertEqual(hit, NF_PLAY)
        r = row(sec, "Play Netflix.", *hit, outcome=outcome, source="learned",
                learned=dict(sl.LAST))
        lane.feed(r, settle=False)

    def test_an_undone_fix_is_dropped_and_never_learnt_again(self):
        with Lane() as lane:
            learnt_netflix(lane)
            self.used(lane)
            lane.feed(row(205, "Pause.", "media", {"action": "pause", "app": "netflix"}))
            self.assertNotIn("playnetflix", lane.fixes())
            self.assertIn("playnetflix", sl.store().dropped)
            self.assertIsNone(sl.decide("Play Netflix."))
            lane.feed(row(400, "play Netflix.", **ASKED),
                      row(410, "Hey, I have this play Netflix that was on my browser.",
                          *NF_PLAY))
            self.assertNotIn("playnetflix", lane.fixes())

    def test_a_corrected_or_failed_fix_is_dropped(self):
        with Lane() as lane:
            learnt_netflix(lane)
            self.used(lane)
            lane.feed(row(208, "No, I said play Spotify.", "spotify_resume", {}))
            self.assertNotIn("playnetflix", lane.fixes())
        with Lane() as lane:
            learnt_netflix(lane)
            self.used(lane, outcome="failed: nothing to play")
            self.assertNotIn("playnetflix", lane.fixes())

    def test_a_kept_fix_counts(self):
        with Lane(now=4000) as lane:
            learnt_netflix(lane)
            self.used(lane)
            lane.feed(row(900, "Pause Spotify.", "media", {"action": "pause", "app": "spotify"}))
            f = lane.fixes()["playnetflix"]
            self.assertEqual((f["hits"], f["kept"]), (1, 1))


class LaneTest(unittest.TestCase):
    def test_both_hearings(self):
        with Lane() as lane:
            learnt_netflix(lane)
            self.assertEqual(sl.decide("Play Netflix.", None), NF_PLAY)
            self.assertEqual(sl.decide("Hey Jarvis, play Netflix please."), NF_PLAY)
            self.assertEqual(sl.decide("Play Netflix.", "Play Net flicks."), NF_PLAY)
            self.assertIsNone(sl.decide("Play Netflix.", "Pause Netflix."))
            self.assertIsNone(sl.decide("Play Netflix.", "How was the pretty account today"))
            self.assertIsNone(sl.decide("Mom, play Netflix."))

    def test_one_misheard_word(self):
        with Lane():
            sl.add_fix(sl.store(), "Play the hunger games trailer.", "youtube_play",
                       {"query": "hunger games trailer"}, "retry")
            self.assertEqual(sl.decide("Play the hunger gamez trailer."),
                             ("youtube_play", {"query": "hunger games trailer"}))
            self.assertEqual(sl.LAST["via"], "soundalike")

    def test_has_evidence_is_respected(self):
        with Lane() as lane:
            learnt_netflix(lane)
            with mock.patch("jarvis.brain.has_evidence", return_value=False):
                self.assertIsNone(sl.decide("Play Netflix."))
            self.assertEqual(sl.LAST["why"], "the words don't ask for it")

    def test_not_for_answers_unsure_wakes_waiting_or_off(self):
        with Lane() as lane:
            learnt_netflix(lane)
            self.assertIsNone(sl.decide("Play Netflix.", answering=True))
            self.assertIsNone(sl.decide("Play Netflix.", unsure=True))
            self.assertIsNone(sl.decide("Play Netflix.", waiting=True))
        self.assertIsNone(sl.decide("Play Netflix."))
        self.assertEqual(sl.LAST["why"], "off")

    def test_a_newer_file_is_read_and_a_hand_edit_cant_add_unsafe_actions(self):
        with Lane(cfg={"reload_check_s": 0}) as lane:
            st = sl.load_store(lane.path)
            sl.add_fix(st, "Play my chill songs.", "spotify_play",
                       {"query": "chill", "kind": "playlist"}, "nightly", source="nightly")
            data = st.as_data()
            data["fixes"]["typehello"] = {"say": "type hello", "tool": "type_text",
                                          "args": {"text": "hello"}}
            lane.path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(sl.decide("Play my chill songs."),
                             ("spotify_play", {"query": "chill", "kind": "playlist"}))
            self.assertNotIn("typehello", sl.store().fixes)

    BOTH = {"steps": [{"tool": "open_app", "args": {"name": "Calculator"}},
                      {"tool": "open_app", "args": {"name": "Paint"}}]}
    WRONG_EP = {"query": "The Bear Season 1 Episode 3", "kind": "file"}

    def test_one_app_never_learns_to_open_two(self):
        # 2026-12-25: "open paint" and "open calculator" each opened both.
        with Lane() as lane:
            lane.feed(row(0, "Open calculator", "open_app", {"name": "Calculator"},
                          "failed: not found"),
                      row(5, "Open paint.", "open_app", {"name": "Paint"},
                          "failed: not found"),
                      row(20, "Open calculator and open paint.", "steps", dict(self.BOTH)))
            self.assertEqual(lane.fixes(), {})

    def test_two_requests_still_learn_two_steps(self):
        with Lane() as lane:
            lane.feed(row(0, "Open calculator and open paint", "ignore", {}, "ignored"),
                      row(20, "Open calculator and open paint.", "steps", dict(self.BOTH)))
            self.assertEqual([f["tool"] for f in lane.fixes().values()], ["steps"])

    def test_numbers_keep_their_roles(self):
        for said, tool, args, bad in (
                ("play the bear episode 1 season 3", "open_place", self.WRONG_EP, True),
                ("play the bear episode one season three", "open_place", self.WRONG_EP, True),
                ("play the bear season 1 episode 3", "open_place", self.WRONG_EP, False),
                ("play the bear s1e3", "open_place", self.WRONG_EP, False),
                ("play the bear season 3 episode 1", "netflix_open",
                 {"title": "The Bear S03E01"}, False),
                ("play the bear episode 2", "open_place", {"query": "The Bear S01E03"}, True),
                ("shift spotify to first monitor", "window",
                 {"action": "move", "app": "spotify", "monitor": 3}, True),
                ("shift spotify to 3rd screen", "window",
                 {"action": "move", "app": "spotify", "monitor": 3}, False)):
            with self.subTest(said=said):
                self.assertEqual(bool(sl.misfit(said, tool, args)), bad)

    def test_a_retry_with_another_number_teaches_nothing(self):
        with Lane() as lane:
            lane.feed(row(0, "Open GTA 5.", "ignore", {}, "ignored"),
                      row(20, "Open GTA 6.", "open_app", {"name": "GTA 6"}))
            self.assertEqual(lane.fixes(), {})

    def test_a_target_neither_command_names_is_not_learnt(self):
        with Lane() as lane:
            lane.feed(row(0, "Shift notion app to third monitor.", "ignore", {}, "ignored"),
                      row(20, "Shift notion app to third monitor.", "window",
                          {"action": "move", "app": "brave", "monitor": 3}))
            self.assertEqual(lane.fixes(), {})

    def test_wrong_stored_fixes_are_skipped_and_stay_in_the_file(self):
        def fix(say, tool, args, frm):
            return {"say": say, "tool": tool, "args": args, "slot": None, "how": "retry",
                    "from": frm, "source": "live", "last": "2026-12-22 11:28:00"}
        ep = "play the bear episode 1 season 3"
        data = {"version": 1, "dropped": {}, "fixes": {
            "openpaint": fix("open paint", "steps", self.BOTH,
                             "Open calculator and open paint."),
            sl.squash(ep): fix(ep, "open_place", self.WRONG_EP, ep + " from my files"),
            "openclod": fix("open clod", "open_app", {"name": "Claude"}, "OpenCloud.")}}
        with Lane(cfg={"reload_check_s": 0}) as lane:
            lane.path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIsNone(sl.decide("Open paint."))
            self.assertIsNone(sl.decide("Play The Bear Episode 1 Season 3."))
            self.assertEqual(list(lane.fixes()), ["openclod"])
            lane.feed(row(0, "Play Netflix.", **ASKED),
                      row(20, "Play Netflix.", *NF_PLAY))           # a save
            kept = json.loads(lane.path.read_text(encoding="utf-8"))["fixes"]
            self.assertEqual(set(kept), set(data["fixes"]) | {"playnetflix"})

    def test_report_and_note(self):
        with Lane() as lane:
            learnt_netflix(lane)
            text = sl.report()
            self.assertIn("play netflix", text)
            self.assertIn("media", text)
            note = lane.dir / "note.json"
            sl.write_note("Learnt 2 fixes overnight (data/learn_report.md).", note)
            self.assertEqual(sl.take_note(note), "Learnt 2 fixes overnight (data/learn_report.md).")
            self.assertIsNone(sl.take_note(note))


def tg_record(sec, text, name, args):
    return logging.makeLogRecord({"name": "jarvis.hooks", "msg": "telegram %r -> %s %s",
                                  "args": (text, name, args), "levelno": logging.INFO,
                                  "levelname": "INFO", "created": ts(sec)})


class TelegramTest(unittest.TestCase):
    def test_a_telegram_retry_from_the_log_lines(self):
        with Lane(telegram=True) as lane:
            hooks = logging.getLogger("jarvis.hooks")
            hooks.handle(tg_record(0, "Set pc vol to 65", "ignore", {}))
            hooks.handle(tg_record(8, "Set pc volume to 67", "volume",
                                   {"direction": "set", "level": 67}))
            sl.flush(ts(60))
            f = lane.fixes()["setpcvolto#"]
            self.assertEqual(f["tool"], "volume")

    def test_voice_then_telegram(self):
        with Lane(telegram=True) as lane:
            sl.observe(row(0, "Play the Sidemen video on YouTube.", "ignore", outcome="ignored"))
            logging.getLogger("jarvis.hooks").handle(
                tg_record(30, "Play the Sidemen video on YouTube", "youtube_play",
                          {"query": "Sidemen"}))
            sl.flush(ts(80))
            f = lane.fixes()["playthesidemenvideoonyoutube"]
            self.assertEqual((f["tool"], f["how"]), ("youtube_play", "telegram"))

    def test_a_failed_telegram_command_teaches_nothing(self):
        with Lane(telegram=True) as lane:
            hooks = logging.getLogger("jarvis.hooks")
            hooks.handle(tg_record(0, "Set pc vol to 65", "ignore", {}))
            hooks.handle(tg_record(8, "Set pc volume to 67", "volume",
                                   {"direction": "set", "level": 67}))
            logging.getLogger("jarvis.telegram").handle(logging.makeLogRecord(
                {"name": "jarvis.telegram", "msg": "telegram: the command failed (%s)",
                 "args": ("ToolError",), "levelno": logging.INFO, "levelname": "INFO",
                 "created": ts(9)}))
            sl.flush(ts(60))
            self.assertEqual(lane.fixes(), {})

    def test_off_removes_the_handler(self):
        with Lane(telegram=True):
            self.assertTrue(any(isinstance(h, sl._TelegramRows)
                                for h in logging.getLogger("jarvis.hooks").handlers))
        self.assertFalse(any(isinstance(h, sl._TelegramRows)
                             for h in logging.getLogger("jarvis.hooks").handlers))


class AppWiringTest(unittest.TestCase):
    def setUp(self):
        from test_habits import run, wired_app
        self.run_cmd, self.wired_app = run, wired_app

    def test_a_learnt_fix_skips_claude(self):
        a, mod = self.wired_app()
        with Lane() as lane, mock.patch("jarvis.habits.enabled", return_value=False), \
                mock.patch("jarvis.quicklane.enabled", return_value=False):
            learnt_netflix(lane)
            entry = self.run_cmd(a, mod, "Play Netflix.", {"alt": "Play Netflix."})
        a.brain.decide.assert_not_called()
        self.assertEqual((entry["tool"], entry["args"], entry["source"], entry["brain"]),
                         (*NF_PLAY, "learned", "learned"))
        self.assertEqual(entry["learned"]["key"], "playnetflix")

    def test_not_after_an_unsure_wake(self):
        a, mod = self.wired_app()
        with Lane() as lane, mock.patch("jarvis.habits.enabled", return_value=False), \
                mock.patch("jarvis.quicklane.enabled", return_value=False):
            learnt_netflix(lane)
            entry = self.run_cmd(a, mod, "Play Netflix.", {"unsure": True})
        a.brain.decide.assert_called_once()
        self.assertNotEqual(entry.get("source"), "learned")

    def test_the_command_log_feeds_observe(self):
        from jarvis import app as app_mod
        a, _mod = self.wired_app()
        d = Path(tempfile.mkdtemp())
        try:
            a.cfg["commands"]["log"] = str(d / "command_log.jsonl")
            with mock.patch.object(sl, "_ON", True), \
                    mock.patch.object(sl, "observe") as obs:
                app_mod.Jarvis._log_command(a, {"t": at(0), "heard": "x", "tool": "ignore"})
            obs.assert_called_once()
            self.assertEqual(obs.call_args[0][0]["heard"], "x")
            with mock.patch.object(sl, "observe", side_effect=RuntimeError("boom")), \
                    mock.patch.object(sl, "_ON", True):
                app_mod.Jarvis._log_command(a, {"t": at(1), "heard": "y"})   # never raises
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_morning_note_once(self):
        a, _mod = self.wired_app()
        a._phrase_notes = True
        with Lane() as lane:
            note = lane.dir / "learn_note.json"
            with mock.patch.object(sl, "NOTE", note):
                sl.write_note("Learnt 3 fixes overnight (data/learn_report.md).")
                a._learn_note({"outcome": "done"})
                a._learn_note({"outcome": "done"})
        self.assertEqual(a._flash.call_count, 1)
        self.assertIn("Learnt 3 fixes", a._flash.call_args[0][0])

    def test_the_morning_note_waits_for_a_real_start(self):
        a, _mod = self.wired_app()
        with Lane() as lane:
            note = lane.dir / "learn_note.json"
            with mock.patch.object(sl, "NOTE", note):
                sl.write_note("Learnt 1 fix overnight.")
                a._learn_note({"outcome": "done"})
                self.assertTrue(note.exists())
        a._flash.assert_not_called()

    def test_start_habits_turns_it_on(self):
        a, _mod = self.wired_app()
        a.cfg["learned"] = {"enabled": True, "window_s": 60.0}
        with mock.patch.object(sl, "enable") as en, \
                mock.patch("jarvis.habits.enable"), \
                mock.patch("jarvis.habits.enabled", return_value=False), \
                mock.patch("jarvis.quicklane.enable"), mock.patch("jarvis.patterns.enable"):
            a._start_habits()
        en.assert_called_once()
        self.assertEqual(en.call_args[0][0]["window_s"], 60.0)
        self.assertEqual(en.call_args[1], {"write": True})


if __name__ == "__main__":
    unittest.main()
