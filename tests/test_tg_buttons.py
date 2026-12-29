"""Tap-to-run buttons for the Telegram bot (jarvis/tg_buttons.py). Fakes only: a fake
clock and made-up command-log rows. Nothing touches data/, the network or a real window;
the offered texts are proven through Jarvis's own local matchers."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from jarvis import (commands, fastlane, phoneir, pccontrol, profiles, quicklane, scroll,
                    stage, tg_buttons as tb, timers)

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
            p = mock.patch.object(tb, name, side_effect=AssertionError("real data read"))
            p.start()
            self.addCleanup(p.stop)
        tb.enable(now=self.clock, rows=[], tg=[])

    def tearDown(self):
        tb.disable()
        quicklane.enable(False)
        for m in (scroll, phoneir, pccontrol):
            m.disable()


EXPECT = {                      # key -> what the local lane must decide
    "pause": ("fastlane", "pause", None), "resume": ("fastlane", "play", None),
    "next": ("fastlane", "next", None), "prev": ("fastlane", "previous", None),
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
    "timer_left": ("timer", {"op": "left"}),
    "timer_cancel": ("timer", {"op": "cancel"}),
    "bright_up": ("brightness", {"screen": "front", "step": 15}),
    "bright_down": ("brightness", {"screen": "front", "step": -15}),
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
        self.assertIsNone(tb.after("pause", "Paused", last("media", {"action": "pause"})))
        self.assertIsNone(tb.home_keyboard())
        self.assertFalse(tb.enabled())


def last(tool, args=None, ok=True):
    """What a Telegram command did (AppHooks.last_remote)."""
    return {"tool": tool, "args": args or {}, "ok": ok}


def at(day, hour=20, minute=0):
    return f"2026-11-{day:02d} {hour:02d}:{minute:02d}:00"


def twice(tool, args, heard="x", hour=12, days=(24, 25)):
    """A habit: done on two different days."""
    return [row(at(d, hour), heard, tool, args) for d in days]


def labels(kb):
    """The suggestions (the last row is always "Move a window")."""
    return [b["text"] for r in kb["keyboard"][:-1] for b in r]


BRAVE3 = {"action": "move", "app": "brave", "monitor": 3}


class KeyboardTest(Base):
    def load(self, *rows, tg=()):
        tb.enable(now=self.clock, rows=[r for group in rows for r in group], tg=list(tg))

    def test_shape_and_limits(self):
        self.load(*[twice("open_app", {"name": f"App {i}"}) for i in range(12)])
        kb = tb.home_keyboard()
        self.assertEqual(set(kb), {"keyboard", "resize_keyboard", "is_persistent"})
        self.assertTrue(kb["resize_keyboard"] and kb["is_persistent"])
        self.assertEqual(kb["keyboard"][-1], [{"text": tb.MOVE_LABEL}])
        self.assertEqual(len(labels(kb)), 8)
        for r in kb["keyboard"]:
            self.assertTrue(1 <= len(r) <= 2)
            self.assertTrue(all(set(b) == {"text"} for b in r))

    def test_refreshed_with_every_reply(self):
        self.load(twice("primary_monitor", {"screen": "2"}, hour=9),
                  twice("primary_monitor", {"screen": "3"}, hour=10))
        first = labels(tb.after("x", "Done.", last("primary_monitor", {"screen": "3"})))
        self.assertEqual(first[0], "Make screen 2 primary")       # the other screen he uses
        self.assertNotIn("Make screen 3 primary", first)          # he has just done it
        self.clock.t += 60
        then = labels(tb.after("x", "Done.", last("spotify_play", {"query": "lofi"})))
        self.assertEqual(then[:2], ["Pause", "Next"])
        self.clock.t += 60
        then = labels(tb.after("x", "Done.", last("media", {"action": "pause"})))
        self.assertEqual(then[0], "Resume")
        then = labels(tb.after("x", "Done.", last("media", {"action": "pause", "app": "brave"})))
        self.assertEqual(then[0], "Resume")                        # not "Play Brave"
        then = labels(tb.after("x", "Done.", last("netflix_open", {})))
        self.assertEqual(then[0], "Play Netflix")
        then = labels(tb.after("x", "Done.", last("move_windows", {"which": "all", "screen": "3"})))
        self.assertEqual(then[:2], ["Put them back", "Move everything to screen 2"])

    def test_plays_and_timers_with_no_text_of_their_own(self):
        for what in (last("pick_song", {"n": 3}), last("pick_video", {"n": 1}),
                     last("streaming", {"site": "prime", "op": "play"})):
            self.assertEqual(labels(tb.after("x", "ok", what))[:2], ["Pause", "Next"], what)
        kb = tb.after("x", "ok", last("streaming", {"site": "prime", "op": "pause"}))
        self.assertEqual(labels(kb)[0], "Play Prime Video")
        self.assertIsNotNone(decided("Play Prime Video"))
        kb = tb.after("x", "ok", last("timer", {"op": "set", "seconds": 60}))
        self.assertEqual(labels(kb)[:2], ["Timer left", "Cancel the timer"])

    def test_a_failed_telegram_command_is_not_what_he_just_did(self):
        self.load(twice("open_app", {"name": "Paint"}))
        for reply, what in (("That didn't work.", last("spotify_play", {"query": "x"})),
                            ("x", last("spotify_play", {"query": "x"}, ok=False)),
                            ("x", None)):
            self.assertEqual(labels(tb.after("x", reply, what))[0], "Open Paint", reply)

    def test_what_he_does_next_and_plays_there(self):
        rows = []
        for d in (23, 24):
            rows += [row(at(d, 20, 0), "x", "open_app", {"name": "Netflix"}),
                     row(at(d, 20, 1), "x", "netflix_open", {"title": "Dark"}),
                     row(at(d, 20, 2), "x", "phone_scene", {"scene": "popcorn", "state": "On"}),
                     row(at(d, 9, 0), "x", "open_app", {"name": "Claude"}),
                     row(at(d, 9, 1), "x", "open_app", {"name": "Paint"})]
        self.load(rows)
        got = labels(tb.after("x", "ok", last("open_app", {"name": "Netflix"})))
        self.assertEqual(got[:2], ["Play Netflix", "Play Dark on Netflix"])

    def test_a_mishearing_never_becomes_a_button(self):
        self.load(twice("open_app", {"name": "Claude"}, heard="Open cloud."),
                  twice("primary_monitor", {"screen": "3"}, heard="make turd monitor primary"))
        got = " ".join(labels(tb.home_keyboard())).lower()
        self.assertIn("open claude", got)
        self.assertIn("make screen 3 primary", got)
        self.assertNotRegex(got, r"cloud|turd")

    def test_safety_words_are_never_offered(self):
        risky = [("type_text", {"text": "hello"}), ("add_task", {"title": "call mom"}),
                 ("screen_task", {"goal": "delete my files"}), ("whatsapp_open", {}),
                 ("open_app", {"name": "WhatsApp"}), ("open_app", {"name": "Outlook mail"}),
                 ("email_draft", {"subject": "x"}), ("jarvis_shutdown", {}), ("lock_pc", {}),
                 ("app_control", {"app": "brave", "action": "close_tab"}),
                 ("spotify_play", {"query": "allowed, allowed"}), ("control_mode", {}),
                 ("netflix_open", {"title": "send money"}), ("timer", {"op": "set"}),
                 ("media", {"action": "stop"}), ("window", {"action": "close", "app": "x"})]
        self.load(*[twice(t, a) for t, a in risky])
        for tool, args in risky:
            got = labels(tb.after("x", "Done.", last(tool, args)))
            self.assertLessEqual(set(got), set(tb._FILL) | {"Timer left", "Cancel the timer"}, tool)

    def test_only_what_worked_on_two_days_lately_is_a_habit(self):
        self.load([row(at(25, 10, m), "x", "open_app", {"name": "Paint"}) for m in range(5)],
                  twice("open_app", {"name": "Old"}, days=(1, 2)),
                  [row(at(d), "x", "open_app", {"name": "Broken"}, outcome=o)
                   for d, o in ((24, "failed"), (25, "done: I couldn't find it."),
                                (26, "stopped"))],
                  twice("open_app", {"name": "Brave"}))
        got = labels(tb.home_keyboard())
        self.assertIn("Open Brave", got)
        for name in ("Open Paint", "Open Old", "Open Broken"):
            self.assertNotIn(name, got)

    def test_recent_use_counts_more(self):
        self.load([row(at(d), "x", "open_app", {"name": "Then"}) for d in (7, 8, 9)],
                  twice("open_app", {"name": "Now"}, days=(25, 26)))
        got = labels(tb.home_keyboard())
        self.assertLess(got.index("Open Now"), got.index("Open Then"))

    def test_a_new_pc_gets_fixed_phrases(self):
        self.assertEqual(labels(tb.home_keyboard()), tb._FILL)

    def test_every_offered_text_is_decided_locally(self):
        stage.enable()
        self.addCleanup(stage.stop)
        done = [("media", {"action": "play", "app": "netflix"}), ("media", {"action": "pause"}),
                ("media", {"action": "next"}), ("volume", {"direction": "set", "level": 30}),
                ("volume", {"direction": "up"}), ("scroll", {"direction": "down"}),
                ("open_app", {"name": "Brave"}), ("open_app", {"name": "Brave", "monitor": 3}),
                ("window", BRAVE3), ("primary_monitor", {"screen": "3"}),
                ("move_windows", {"which": "all", "screen": "3"}),
                ("app_control", {"action": "full_screen", "app": "brave"}),
                ("spotify_resume", {}), ("spotify_play", {"query": "liked songs"}),
                ("spotify_play", {"query": "Kesariya"}), ("netflix_open", {"title": "Dark"}),
                ("phone_scene", {"scene": "speaker", "state": "Off"}),
                ("start_second_brain", {}), ("guardian", {"ask": "next"}),
                ("brightness", {"step": -15})]
        for tool, args in done:
            text = tb._say(tool, args)
            self.assertTrue(text and tb._ok_text(text), (tool, args, text))
            got = stage.match(text) if tool == "move_windows" else decided(text)
            self.assertIsNotNone(got, f"{tool}: {text!r}")
        for text in tb._FILL + [b for _, b in tb._PAIRS]:
            self.assertIsNotNone(decided(text), text)


class TokensTest(Base):
    def test_ids_are_short_random_and_expire(self):
        d = tb._token("pause")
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
            self.assertEqual(profiles.parse_choice(name),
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

    def test_the_reply_to_a_command_that_asks_carries_the_choices(self):
        kb = tb.after("x", "Which Netflix profile? I see Arjun, Mom or Kids", None)
        self.assertEqual(commands_of(kb), ["Arjun", "Mom"])


class RealReadersTest(unittest.TestCase):
    """The keyboard reads the command log and the Telegram lines itself (a temp folder, never data/): all of
    them once, then only what the command log gained."""

    def test_first_read_then_only_new_rows(self):
        def lines(*names):
            return "".join(json.dumps(row(at(d), "x", "open_app", {"name": n})) + "\n"
                           for n in names for d in (24, 25))

        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            log = d / "command_log.jsonl"
            log.write_text(lines("Brave") + "not json\n", encoding="utf-8")
            (d / "jarvis.log").write_text("".join(
                f"2026-11-{day} 09:00:00,123 INFO telegram 'open popcorn' -> phone_scene "
                "{'scene': 'popcorn', 'state': 'On'}\n" for day in (25, 26)), encoding="utf-8")
            tb.enable(now=Clock(), data_dir=d)
            self.addCleanup(tb.disable)

            def apps():
                return {t for t in labels(tb.home_keyboard()) if t.startswith("Open ")}

            self.assertEqual(apps(), {"Open Brave", "Open popcorn"})
            with open(log, "a", encoding="utf-8") as f:
                f.write(lines("Claude") + '{"half')
            with mock.patch.object(tb, "read_jsonl", side_effect=AssertionError("re-read")):
                self.assertEqual(apps(), {"Open Brave", "Open Claude", "Open popcorn"})
            log.write_text(lines("Paint"), encoding="utf-8")          # rotated
            self.assertIn("Open Paint", apps())


class NoDashesTest(unittest.TestCase):
    def test_source_has_no_em_or_en_dashes(self):
        for p in (Path(tb.__file__), Path(__file__)):
            self.assertNotRegex(p.read_text(encoding="utf-8"), DASHES, p.name)


if __name__ == "__main__":
    unittest.main()
