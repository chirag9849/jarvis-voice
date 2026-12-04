"""Tap-to-run buttons for the Telegram bot (jarvis/tg_buttons.py). Fakes only: a fake
clock, a made-up patterns table, made-up command-log rows. Nothing touches data/, the
network or a real window; the phrases are proven through Jarvis's own local matchers."""
import re
import unittest
from datetime import datetime
from unittest import mock

from jarvis import (commands, fastlane, habits, patterns, phoneir, pccontrol, profiles, quicklane,
                    scroll, tg_buttons as tb, timers)

DASHES = "[" + chr(0x2013) + chr(0x2014) + "]"
T0 = datetime(2026, 11, 27, 21, 0, 0).timestamp()        # an evening


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def row(t, heard, tool, args, outcome="done", **more):
    r = {"t": t, "heard": heard, "tool": tool, "args": args, "outcome": outcome,
         "source": "voice"}
    r.update(more)
    return r


def tg(t, heard, tool, args):
    return {"t": t, "heard": heard, "tool": tool, "args": args, "source": "telegram",
            "outcome": "done"}


def decided(text):
    """What Jarvis's local lanes decide for these words (no model), or None."""
    got = commands.match(text, "model")
    if got:
        return got
    for mod in (scroll, phoneir, pccontrol):
        got = mod.match(text, None)
        if got:
            return got
    got = timers._match(text)
    if got:
        return got
    req = fastlane.parse(text)
    if req is not None:
        return ("fastlane", req.lane, req.app)
    return quicklane.decide(text)


def buttons(kb):
    return [b for row_ in kb["inline_keyboard"] for b in row_]


def commands_of(kb):
    return [tb.resolve(b["callback_data"]) for b in buttons(kb)]


class Base(unittest.TestCase):
    def setUp(self):
        scroll.enable()
        phoneir.enable({})
        pccontrol.enable()
        quicklane.enable(True)
        self.clock = Clock()
        # The real history files must never be read: any reader raises.
        for name in ("read_jsonl", "read_log_lines", "telegram_rows"):
            p = mock.patch.object(habits, name, side_effect=AssertionError("real data read"))
            p.start()
            self.addCleanup(p.stop)
        tb.enable(now=self.clock, patterns={}, rows=[], tg=[])

    def tearDown(self):
        tb.disable()
        quicklane.enable(False)
        for m in (scroll, phoneir, pccontrol):
            m.disable()


EXPECT = {                      # key -> what the local lane must decide
    "pause": ("fastlane", "pause", None), "resume": ("fastlane", "play", None),
    "next": ("fastlane", "next", None), "prev": ("fastlane", "previous", None),
    "next_song": ("fastlane", "next", None), "prev_song": ("fastlane", "previous", None),
    "next_ep": ("fastlane", "next_episode", None),
    "vol_up": ("fastlane", "volume", None), "vol_down": ("fastlane", "volume", None),
    "mute": ("fastlane", "mute", None), "unmute": ("fastlane", "mute", None),
    "fs": ("fastlane", "full_screen", None), "nfs": ("fastlane", "exit_full_screen", None),
    "scroll_down": ("scroll", {"direction": "down", "pages": 1, "amount": "page"}),
    "scroll_up": ("scroll", {"direction": "up", "pages": 1, "amount": "page"}),
    "popcorn_on": ("phone_scene", {"scene": "popcorn", "state": "On"}),
    "popcorn_off": ("phone_scene", {"scene": "popcorn", "state": "Off"}),
    "cinema_on": ("phone_scene", {"scene": "projector", "state": "On"}),
    "cinema_off": ("phone_scene", {"scene": "projector", "state": "Off"}),
    "jukebox_on": ("phone_scene", {"scene": "speaker", "state": "On"}),
    "jukebox_off": ("phone_scene", {"scene": "speaker", "state": "Off"}),
    "lock": ("lock_pc", {}),
    "whats_next": ("guardian", {"ask": "next"}),
    "today": ("guardian", {"ask": "today"}),
    "guardian_log": ("guardian", {"ask": "log"}),
    "timer_left": ("timer", {"op": "left"}),
    "timer_cancel": ("timer", {"op": "cancel"}),
    "bright_up": ("brightness", {"screen": "front", "step": 15}),
    "bright_down": ("brightness", {"screen": "front", "step": -15}),
    "screen1": ("window", {"action": "move", "monitor": 1}),
    "screen2": ("window", {"action": "move", "monitor": 2}),
    "screen3": ("window", {"action": "move", "monitor": 3}),
    "play_spotify": ("fastlane", "play", "spotify"),
    "play_netflix": ("fastlane", "play", "netflix"),
    "play_youtube": ("fastlane", "play", "youtube"),
    "play_prime": ("fastlane", "play", "prime"),
    "play_hotstar": ("fastlane", "play", "hotstar"),
}


class PhrasesTest(Base):
    def test_every_fixed_phrase_is_decided_locally_to_the_right_thing(self):
        self.assertEqual(set(EXPECT), set(tb.P), "a phrase has no expectation")
        for key, (label, text) in tb.P.items():
            got = decided(text)
            self.assertIsNotNone(got, f"{key}: {text!r} is not decided locally")
            want = EXPECT[key]
            self.assertEqual(tuple(got), tuple(want), f"{key}: {text!r}")

    def test_labels_are_plain_and_short(self):
        for key, (label, text) in tb.P.items():
            self.assertLessEqual(len(label), 24, key)
            self.assertEqual(label, tb._plain(label), key)
            self.assertTrue(label.isascii(), key)
            self.assertNotRegex(label + text, DASHES)

    def test_none_of_them_is_a_never_phrase(self):
        for key, (label, text) in tb.P.items():
            self.assertTrue(tb._ok_text(text), text)
            self.assertNotRegex(text, r"(?i)allowed|delete|shut ?down|password|send ")


class RemoteTest(Base):
    def test_the_panel(self):
        kb = tb.remote()
        bs = buttons(kb)
        labels = {b["text"] for b in bs}
        for want in ("Pause", "Resume", "Next", "Previous", "Volume up", "Volume down",
                     "Full screen", "Exit full screen", "Scroll down", "Scroll up",
                     "Popcorn on", "Popcorn off", "Cinema on", "Cinema off", "Lock PC",
                     "What's next", "Mute"):
            self.assertIn(want, labels)
        for r in kb["inline_keyboard"]:
            self.assertLessEqual(len(r), 3)
        self.assertEqual(kb["inline_keyboard"][-1],
                         [{"text": tb.MOVE_LABEL, "callback_data": tb.MOVE_DATA}])
        self.assertEqual(tb.resolve(tb.MOVE_DATA), "/move")
        for b in bs:
            self.assertLessEqual(len(b["callback_data"].encode()), 64)
            self.assertLessEqual(len(b["text"]), 24)
            if b["callback_data"] == tb.MOVE_DATA:
                continue
            text = tb.resolve(b["callback_data"])
            self.assertIsNotNone(text, b)
            self.assertIsNotNone(decided(text), text)

    def test_panel_ids_never_expire(self):
        kb = tb.remote()
        self.clock.t += 7 * 86400
        self.assertTrue(all(tb.resolve(b["callback_data"]) for b in buttons(kb)))
        self.assertIsNone(tb.resolve("b:r99"))

    def test_off_means_nothing(self):
        kb = tb.remote()
        tb.disable()
        self.assertIsNone(tb.resolve(buttons(kb)[0]["callback_data"]))
        self.assertIsNone(tb.after("pause", "Paused", {"text": "pause", "tool": "media",
                                                       "args": {"action": "pause"},
                                                       "ok": True, "at": 0}))
        self.assertFalse(tb.enabled())


def last(tool, args=None, text="", ok=True):
    return {"text": text, "tool": tool, "args": args or {}, "ok": ok, "at": T0}


class AfterTest(Base):
    def go(self, text, tool, args=None, reply="Done."):
        return tb.after(text, reply, last(tool, args, text))

    def texts(self, kb):
        return [t.lower() for t in commands_of(kb)] if kb else []

    def test_playing_something_offers_controls(self):
        kb = self.go("play Netflix", "media", {"action": "play", "app": "netflix"})
        t = self.texts(kb)
        for want in ("pause", "next episode", "full screen", "volume up", "volume down"):
            self.assertIn(want, t)
        self.assertLessEqual(len(buttons(kb)), 6)
        kb = self.go("play Kesariya", "spotify_play", {"query": "Kesariya", "kind": "track"})
        t = self.texts(kb)
        for want in ("pause", "next song", "previous song", "volume up"):
            self.assertIn(want, t)
        self.assertNotIn("full screen", t)
        kb = self.go("play the newest MKBHD video", "youtube_play", {"query": "MKBHD"})
        self.assertIn("next", self.texts(kb))
        self.assertIn("full screen", self.texts(kb))

    def test_pause_offers_the_right_resume(self):
        kb = self.go("pause Spotify", "media", {"action": "pause", "app": "spotify"})
        self.assertEqual(self.texts(kb), ["play spotify"])
        kb = self.go("pause", "media", {"action": "pause"})
        self.assertEqual(self.texts(kb), ["resume"])
        kb = self.go("pause Netflix", "media", {"action": "pause", "app": "netflix"})
        self.assertEqual(self.texts(kb), ["play netflix"])
        kb = self.go("pause", "streaming", {"site": "prime", "op": "pause"})
        self.assertEqual(self.texts(kb), ["play prime video"])

    def test_volume_offers_both_directions_same_first(self):
        up = self.texts(self.go("louder", "volume", {"direction": "up"}))
        self.assertEqual(up[:2], ["volume up", "volume down"])
        down = self.texts(self.go("quieter", "volume", {"direction": "down"}))
        self.assertEqual(down[:2], ["volume down", "volume up"])

    def test_scroll(self):
        t = self.texts(self.go("scroll down", "scroll", {"direction": "down"}))
        self.assertEqual(t[:2], ["scroll down", "scroll up"])
        t = self.texts(self.go("scroll up", "scroll", {"direction": "up"}))
        self.assertEqual(t[:2], ["scroll up", "scroll down"])

    def test_window_move_offers_the_other_screens(self):
        kb = self.go("move Spotify to screen 2", "window",
                     {"action": "move", "app": "Spotify", "monitor": 2})
        self.assertEqual(self.texts(kb)[:2], ["move this to screen 1", "move this to screen 3"])

    def test_timer_and_scene_and_full_screen(self):
        t = self.texts(self.go("set a timer for 10 minutes", "timer",
                               {"op": "set", "seconds": 600}))
        self.assertEqual(t, ["timer left", "cancel the timer"])
        for scene, on, off in (("popcorn", "open popcorn", "close popcorn"),
                               ("projector", "open cinema", "close cinema"),
                               ("speaker", "open jukebox", "close jukebox")):
            self.assertEqual(self.texts(self.go(on, "phone_scene",
                                                {"scene": scene, "state": "On"})), [off])
            self.assertEqual(self.texts(self.go(off, "phone_scene",
                                                {"scene": scene, "state": "Off"})), [on])
        t = self.texts(self.go("full screen", "app_control",
                               {"app": "netflix", "action": "full_screen"}))
        self.assertEqual(t[0], "exit full screen")
        t = self.texts(self.go("exit full screen", "app_control",
                               {"app": "netflix", "action": "exit_full_screen"}))
        self.assertEqual(t[0], "full screen")

    def test_steps_use_the_last_one(self):
        kb = self.go("open Spotify and play Kesariya", "steps",
                     {"steps": [{"tool": "open_app", "args": {"name": "Spotify"}},
                                {"tool": "spotify_play", "args": {"query": "Kesariya"}}]})
        self.assertIn("next song", self.texts(kb))

    def test_again_only_when_safe(self):
        kb = self.go("play Kesariya on Spotify", "spotify_play", {"query": "Kesariya"})
        self.assertIn("play kesariya on spotify", self.texts(kb))
        self.assertIn("Again", [b["text"] for b in buttons(kb)])
        # the same direction is not offered twice
        kb = self.go("volume up", "volume", {"direction": "up"})
        self.assertEqual(self.texts(kb).count("volume up"), 1)
        # never again for pause, and nothing for tools that create things
        kb = self.go("pause", "media", {"action": "pause"})
        self.assertNotIn("Again", [b["text"] for b in buttons(kb)])

    def test_nothing_risky_is_ever_offered(self):
        risky = [("type hello", "type_text", {"text": "hello"}),
                 ("remind me to call mom", "add_task", {"title": "call mom"}),
                 ("message mom hi", "screen_task", {"goal": "x", "app": "whatsapp"}),
                 ("email Rohan", "email_draft", {"subject": "x", "body": "y"}),
                 ("open chat with Mom", "whatsapp_open", {"contact": "Mom"}),
                 ("shut down", "jarvis_shutdown", {}),
                 ("set a timer", "timer", {"op": "set", "seconds": 60}),
                 ("delete the file", "ignore", {}),
                 ("dictate", "dictate", {}),
                 ("hello", "answer", {"text": "hi"}),
                 ("what?", "ask", {"text": "which?"})]
        for text, tool, args in risky:
            kb = tb.after(text, "Done.", last(tool, args, text))
            if kb is None:
                continue
            for cmd in commands_of(kb):
                self.assertNotRegex(cmd, tb._NEVER.pattern if False else r"(?i)allowed|delete|"
                                    r"shut ?down|type |send|email|message|password|dictate")
            if tool in ("type_text", "add_task", "screen_task", "email_draft",
                        "whatsapp_open", "jarvis_shutdown", "ignore", "dictate", "answer",
                        "ask"):
                self.fail(f"{tool} should offer nothing, got {commands_of(kb)}")
            self.assertNotIn("Again", [b["text"] for b in buttons(kb)])

    def test_failed_or_unknown_commands_offer_nothing(self):
        self.assertIsNone(tb.after("pause", "x", last("media", {"action": "pause"}, "pause",
                                                      ok=False)))
        self.assertIsNone(tb.after("blah", "x", None))
        self.assertIsNone(tb.after("blah", "x", {"text": "blah", "tool": None, "args": {},
                                                 "ok": True, "at": 0}))
        self.assertIsNone(tb.after("blah", "x", last("ignore")))

    def test_a_question_in_the_reply_gets_option_buttons_not_follow_ups(self):
        kb = tb.after("play something on netflix",
                      "Which Netflix profile? I see Arjun, Mom or Kids",
                      last("netflix_open", {"title": "x"}, "play something on netflix"))
        self.assertEqual(commands_of(kb), ["Arjun", "Mom"])
        self.assertIsNone(tb.after("play", "What should I play on Netflix?",
                                   last("ask", {}, "play")))

    def test_keyboard_shape_and_limits(self):
        kb = self.go("play Netflix", "media", {"action": "play", "app": "netflix"})
        self.assertEqual(list(kb), ["inline_keyboard"])
        self.assertLessEqual(len(buttons(kb)), 6)
        for r in kb["inline_keyboard"]:
            self.assertTrue(1 <= len(r) <= 3)
        for b in buttons(kb):
            self.assertEqual(set(b), {"text", "callback_data"})
            self.assertTrue(b["callback_data"].startswith("b:"))
            self.assertLessEqual(len(b["callback_data"].encode()), 64)
            self.assertLessEqual(len(b["text"]), 24)
            self.assertTrue(b["text"].isascii())

    def test_every_offered_phrase_is_decided_locally(self):
        cases = [("media", {"action": "play", "app": "netflix"}),
                 ("media", {"action": "pause", "app": "spotify"}),
                 ("media", {"action": "next", "app": "spotify"}),
                 ("media", {"action": "mute"}),
                 ("spotify_play", {"query": "x"}), ("youtube_play", {"query": "x"}),
                 ("volume", {"direction": "set", "level": 30}),
                 ("scroll", {"direction": "down"}),
                 ("window", {"action": "move", "monitor": 1}),
                 ("app_control", {"action": "full_screen", "app": "youtube"}),
                 ("phone_scene", {"scene": "popcorn", "state": "On"}),
                 ("timer", {"op": "left"}), ("brightness", {"step": 15}),
                 ("guardian", {"ask": "next"}), ("guardian", {"ask": "today"})]
        for tool, args in cases:
            kb = self.go("whatever", tool, args)
            for cmd in commands_of(kb):
                if cmd.lower() == "whatever":
                    continue                      # "Again" repeats his own words
                self.assertIsNotNone(decided(cmd), f"{tool}: {cmd!r}")


class PatternsTest(Base):
    def table(self):
        rows = []
        for day in (21, 22, 23, 24):
            rows.append(row(f"2026-11-{day} 21:00:00", "play my liked songs", "spotify_play",
                            {"query": "liked songs", "kind": "playlist"}))
            rows.append(row(f"2026-11-{day} 21:00:30", "open popcorn", "phone_scene",
                            {"scene": "popcorn", "state": "On"}))
        return patterns.build(rows), rows

    def test_what_he_usually_does_next_with_his_own_words(self):
        data, rows = self.table()
        self.assertEqual(patterns.next_after(data, "play Liked Songs on Spotify")[0],
                         "projector + speaker on")
        tb.enable(now=self.clock, patterns=data, rows=rows, tg=[])
        kb = tb.after("play my liked songs", "Playing.",
                      last("spotify_play", {"query": "liked songs", "kind": "playlist"},
                           "play my liked songs"))
        t = [c.lower() for c in commands_of(kb)]
        self.assertIn("open popcorn", t)
        self.assertEqual(t[:1], ["pause"])                 # follow-ups come first
        self.assertTrue(all(decided(c) or c == "play my liked songs" for c in commands_of(kb)))

    def test_pattern_phrase_is_the_one_he_said_most(self):
        data, rows = self.table()
        rows += [row("2026-11-25 21:00:30", "turn on popcorn", "phone_scene",
                     {"scene": "popcorn", "state": "On"})]
        tb.enable(now=self.clock, patterns=data, rows=rows, tg=[])
        tb.home_keyboard()                                  # reads the history once
        self.assertEqual(tb._phrase_for("projector + speaker on"), "open popcorn")
        self.assertEqual(tb._phrase_for("play Liked Songs on Spotify"), "play my liked songs")
        self.assertEqual(tb._phrase_for("projector off"), "close cinema")
        self.assertIsNone(tb._phrase_for("play from the drives"))
        self.assertEqual(tb._phrase_for("full screen Netflix"), "full screen")

    def test_usual_at_this_time_of_day(self):
        data, rows = self.table()
        tb.enable(now=self.clock, patterns=data, rows=rows, tg=[])
        kb = tb.after("scroll down", "Done.", last("scroll", {"direction": "down"},
                                                  "scroll down"))
        t = [c.lower() for c in commands_of(kb)]
        self.assertEqual(t[:2], ["scroll down", "scroll up"])
        self.assertIn("play my liked songs", t)            # evening habit
        self.clock.t = datetime(2026, 11, 27, 8, 0).timestamp()  # morning: none of it
        kb = tb.after("scroll down", "Done.", last("scroll", {"direction": "down"},
                                                  "scroll down"))
        self.assertNotIn("play my liked songs", [c.lower() for c in commands_of(kb)])

    def test_patterns_that_are_not_safe_are_dropped(self):
        data = {"after": {"scroll down": {"draft an email": 5}}, "after_n": {"scroll down": 5},
                "by_time": {"evening": {"message on WhatsApp": 9, "set a timer": 9,
                                        "open Netflix": 4}}}
        tb.enable(now=self.clock, patterns=data, rows=[], tg=[])
        kb = tb.after("scroll down", "x", last("scroll", {"direction": "down"}, "scroll down"))
        t = [c.lower() for c in commands_of(kb)]
        self.assertNotIn("draft an email", t)
        self.assertTrue(all("whatsapp" not in c and "timer" not in c for c in t))
        self.assertIn("open netflix", t)


class TokensTest(Base):
    def test_ids_are_short_random_and_expire(self):
        kb = tb.after("play Netflix", "ok", last("media", {"action": "play",
                                                          "app": "netflix"}, "play Netflix"))
        d = buttons(kb)[0]["callback_data"]
        self.assertLessEqual(len(d.encode()), 64)
        self.assertEqual(tb.resolve(d), "pause")
        self.clock.t += 29 * 60
        self.assertEqual(tb.resolve(d), "pause")
        self.clock.t += 2 * 60
        self.assertIsNone(tb.resolve(d))

    def test_unknown_and_bad_data(self):
        for bad in (None, "", "x", "b:", "b:nope", "c:abc", "b:" + "a" * 80, 5):
            self.assertIsNone(tb.resolve(bad), bad)

    def test_same_text_keeps_its_id_and_the_table_is_capped(self):
        a = tb._token("pause")
        b = tb._token("pause")
        self.assertEqual(a, b)
        for i in range(500):
            tb._token(f"play song number {i}")
        self.assertLessEqual(len(tb._tokens), 200)
        self.assertEqual(len(tb._by_text), len(tb._tokens))
        self.assertIsNone(tb.resolve(a))                    # the oldest fell out

    def test_ids_differ(self):
        ids = {tb._token(f"play {i}") for i in range(50)}
        self.assertEqual(len(ids), 50)

    def test_a_token_whose_text_is_not_ok_resolves_to_nothing(self):
        d = tb._token("delete my files")
        self.assertIsNone(tb.resolve(d))
        d = tb._token("allowed, allowed")
        self.assertIsNone(tb.resolve(d))


class OptionsTest(Base):
    def texts(self, q):
        kb = tb.options(q)
        return [b["text"] for b in buttons(kb)] if kb else None

    def test_profiles(self):
        q = "Which Netflix profile? I see Arjun, Mom or Kids"
        self.assertEqual(self.texts(q), ["Arjun", "Mom"])            # never a Kids profile
        kb = tb.options(q)
        for b in buttons(kb):
            name = tb.resolve(b["callback_data"])
            self.assertEqual(profiles.parse_choice(name, names=["Arjun", "Mom", "Kids"]),
                             ("name", name))

    def test_lists(self):
        self.assertEqual(self.texts("Which one: Kesariya, Raataan Lambiyan or Apna Bana Le?"),
                         ["Kesariya", "Raataan Lambiyan", "Apna Bana Le"])
        self.assertEqual(self.texts("Do you mean Invincible or Invincible Fight Girl?"),
                         ["Invincible", "Invincible Fight Girl"])
        self.assertEqual(self.texts("Spotify, or YouTube?"), ["Spotify", "YouTube"])
        kb = tb.options("Which show? I see Dark, Money Heist or Narcos")
        self.assertEqual(commands_of(kb), ["Dark", "Money Heist", "Narcos"])
        kb = tb.options("Which one: A1, B2, C3, D4, E5, F6, G7, H8?")
        self.assertEqual(len(buttons(kb)), 6)

    def test_yes_no(self):
        kb = tb.options('Type "hello"?')
        self.assertEqual(commands_of(kb), ["yes", "no"])
        kb = tb.options("Do you want me to open it on screen 2?")
        self.assertEqual(commands_of(kb), ["yes", "no"])

    def test_no_buttons_for_open_questions(self):
        for q in ("Which show?", "What should I play on Netflix?", "Which Netflix profile?",
                  "", None, "Done.", "Playing Kesariya"):
            self.assertIsNone(tb.options(q), q)

    def test_never_for_allowed_or_deletes_or_sending_or_money(self):
        for q in ('Say "allowed, allowed" to delete it.',
                  "Delete report.pdf? Reply allowed, allowed.",
                  "Do you want me to delete these 3 files?",
                  "Send Mom this message: hi?",
                  "Send \"on my way\" to Mom? Say allowed, allowed.",
                  "Pay Rs 500 to Rohan or cancel?",
                  "Which one: delete all, keep all?",
                  "Should I send the email?",
                  "Do you want me to type the password?"):
            self.assertIsNone(tb.options(q), q)

    def test_unsafe_options_are_dropped(self):
        self.assertIsNone(tb.options("Do you mean close the tab or play Kesariya?"))

    def test_off(self):
        tb.disable()
        self.assertIsNone(tb.options("Spotify, or YouTube?"))


class HomeKeyboardTest(Base):
    def rows(self):
        out = []
        for d in range(20, 27):
            out.append(row(f"2026-11-{d} 10:00:00", "Exit full screen.", "app_control",
                           {"app": "netflix", "action": "exit_full_screen"},
                           heard_2="Exit full screen."))
            out.append(row(f"2026-11-{d} 10:01:00", "Pause.", "media", {"action": "pause"}))
        for d in (21, 22, 23):
            out.append(row(f"2026-11-{d} 11:00:00", "Play my liked songs", "spotify_play",
                           {"query": "liked songs", "kind": "playlist"}))
        # noise that must never reach the keyboard
        out += [row("2026-11-25 12:00:00", "type hello world", "type_text", {"text": "hello"})] * 5
        out += [row("2026-11-25 12:00:00", "delete my downloads", "screen_task", {"goal": "x"})] * 5
        out += [row("2026-11-25 12:00:00", "Play Netflix", "media", {"action": "play"},
                    outcome="failed")] * 5
        out += [row("2026-11-25 12:00:00", "Hey Jarvis", "ignore", {}, source="wake")] * 5
        out += [row("2026-11-25 12:00:00", "open popcorn", "phone_scene",
                    {"scene": "popcorn", "state": "On"}, heard_2="open pop on")] * 5
        out += [row("2026-10-01 12:00:00", "Volume up", "volume", {"direction": "up"})] * 5
        return out

    def test_built_from_history_rows(self):
        tgrows = [tg("2026-11-26 09:00:00", "open popcorn", "phone_scene",
                     {"scene": "popcorn", "state": "On"}),
                  tg("2026-11-26 09:30:00", "open popcorn", "phone_scene",
                     {"scene": "popcorn", "state": "On"}),
                  tg("2026-11-26 09:31:00", "send hi to mom", "screen_task", {"goal": "x"}),
                  tg("2026-11-26 09:32:00", "send hi to mom", "screen_task", {"goal": "x"})]
        tb.enable(now=self.clock, rows=self.rows(), tg=tgrows)
        kb = tb.home_keyboard()
        self.assertEqual(set(kb), {"keyboard", "resize_keyboard", "is_persistent"})
        self.assertTrue(kb["resize_keyboard"] and kb["is_persistent"])
        self.assertEqual(kb["keyboard"][-1], [{"text": tb.MOVE_LABEL}])
        labels = [b["text"] for r in kb["keyboard"][:-1] for b in r]
        self.assertEqual(set(labels), {"Exit full screen", "Pause", "Play my liked songs",
                                       "Open popcorn"})
        self.assertLessEqual(len(labels), 8)
        for r in kb["keyboard"]:
            self.assertTrue(all(set(b) == {"text"} for b in r))
        for text in labels:
            self.assertNotRegex(text.lower(), r"type|delete|send|hey jarvis|volume")

    def test_not_enough_history_is_none(self):
        tb.enable(now=self.clock, rows=self.rows()[:2], tg=[])
        self.assertIsNone(tb.home_keyboard())
        tb.enable(now=self.clock, rows=[], tg=[])
        self.assertIsNone(tb.home_keyboard())

    def test_top_fake_and_filtering(self):
        tb.enable(now=self.clock, top=["pause", ("next", 5), "volume up", "delete my files",
                                       "type hello", "allowed, allowed", "shut down",
                                       "a very long command that goes on and on forever"])
        kb = tb.home_keyboard()
        labels = [b["text"] for r in kb["keyboard"][:-1] for b in r]
        self.assertEqual(sorted(labels), ["Next", "Pause", "Volume up"])

    def test_caches_and_rebuilds_after_ten_minutes(self):
        calls = []
        orig = tb._build_home

        def counting():
            calls.append(1)
            return orig()
        tb._build_home = counting
        try:
            tb.enable(now=self.clock, top=["pause", "next", "volume up", "resume"])
            first = tb.home_keyboard()
            self.assertIs(tb.home_keyboard(), first)
            self.clock.t += 9 * 60
            tb.home_keyboard()
            self.assertEqual(len(calls), 1)
            self.clock.t += 2 * 60
            tb.home_keyboard()
            self.assertEqual(len(calls), 2)
        finally:
            tb._build_home = orig

    def test_off(self):
        tb.disable()
        self.assertIsNone(tb.home_keyboard())


class RealReadersTest(unittest.TestCase):
    """The keyboard reads the same files habits.py does (a temp folder, never data/)."""

    def test_command_log_and_telegram_log_lines(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with open(d / "command_log.jsonl", "w", encoding="utf-8") as f:
                for day in (24, 25, 26):
                    f.write(json.dumps(row(f"2026-11-{day} 10:00:00", "Next song.", "media",
                                           {"action": "next", "app": "spotify"})) + "\n")
                f.write("not json\n")
            with open(d / "jarvis.log", "w", encoding="utf-8") as f:
                for m in (1, 2):
                    f.write(f"2026-11-26 09:0{m}:00,123 INFO telegram 'open popcorn' -> "
                            "phone_scene {'scene': 'popcorn', 'state': 'On'}\n")
                    f.write(f"2026-11-26 09:1{m}:00,123 INFO telegram 'Volume up' -> "
                            "volume {'direction': 'up'}\n")
            tb.enable(now=Clock(), data_dir=d)
            try:
                kb = tb.home_keyboard()
                labels = sorted(b["text"] for r in kb["keyboard"][:-1] for b in r)
                self.assertEqual(labels, ["Next song", "Open popcorn", "Volume up"])
            finally:
                tb.disable()


class NoDashesTest(unittest.TestCase):
    def test_source_has_no_em_or_en_dashes(self):
        from pathlib import Path
        for p in (Path(tb.__file__), Path(__file__)):
            self.assertNotRegex(p.read_text(encoding="utf-8"), DASHES, p.name)


if __name__ == "__main__":
    unittest.main()
