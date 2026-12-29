"""'Open Handy' dictation and the local / cloud hearing switch (design note). Fakes
only: no real keys, mic, Handy or settings files of his."""
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from jarvis import handy, hearing


class HandyWordsTest(unittest.TestCase):
    def setUp(self):
        handy.enable({})

    def tearDown(self):
        handy.disable()

    def test_his_phrases(self):
        for t in ("Jarvis, open Handy.", "open handy", "start Handy", "dictate with Handy",
                  "Handy dictation", "type with handy", "use Handy", "open Handi"):
            self.assertEqual(handy.match(t), ("handy", {}), t)

    def test_not_requests(self):
        for t in ("that will come in handy", "close Handy", "the handyman is here",
                  "handy settings", "it's handy", "open Spotify"):
            self.assertIsNone(handy.match(t), t)

    def test_other_hearing_must_agree(self):
        self.assertIsNone(handy.match("open Handy", "open Spotify"))
        self.assertEqual(handy.match("open Handy", "open Handi"), ("handy", {}))

    def test_off_until_enabled(self):
        handy.disable()
        self.assertIsNone(handy.match("open Handy"))


class HandySettingsTest(unittest.TestCase):
    def test_his_binding(self):
        self.assertEqual(handy.keys_of("alt_left+e"), [0xA4, 0x45])
        self.assertEqual(handy.keys_of("ctrl+shift+space"), [0x11, 0x10, 0x20])
        self.assertIsNone(handy.keys_of("ctrl+mystery"))

    def test_reads_his_settings_file_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "settings_store.json"
            f.write_text(json.dumps({"settings": {
                "bindings": {"transcribe": {"current_binding": "alt_left+e"},
                             "cancel": {"current_binding": "escape"}},
                "shortcut_activation": "hold_or_toggle"}}), encoding="utf-8")
            got = handy.settings(f)
            self.assertEqual(got, {"transcribe": [0xA4, 0x45], "cancel": [0x1B],
                                   "mode": "hold_or_toggle"})
            self.assertEqual(handy.settings(Path(tmp) / "missing.json")["transcribe"],
                             [0xA4, 0x45])

    def test_history_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "history.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE transcription_history (id INTEGER PRIMARY KEY "
                        "AUTOINCREMENT, file_name TEXT, timestamp INTEGER, title TEXT, "
                        "transcription_text TEXT, post_processed_text TEXT)")
            con.execute("INSERT INTO transcription_history (file_name, timestamp, title, "
                        "transcription_text) VALUES ('a', 100, 't', 'old one')")
            con.execute("INSERT INTO transcription_history (file_name, timestamp, title, "
                        "transcription_text) VALUES ('b', 200, 't', 'hello there')")
            con.commit()
            con.close()
            self.assertEqual(handy.history_text(150, db), "hello there")
            self.assertEqual(handy.history_text(300, db), "")


class FakeListener:
    def __init__(self, mic):
        self.last_speech_at = 0.0
        self.watching = []
        self.pc_sound = mock.Mock()
        self.pc_sound.mic_taken = mic

    def speech_watch(self, on):
        self.watching.append(on)


class HandyRunTest(unittest.TestCase):
    def run_dictation(self, *, said=True, cancel=None, mode="hold_or_toggle", text="hi there"):
        presses = []
        state = {"rec": False}

        def down(keys):
            presses.append(("down", tuple(keys)))
            if mode != "hold" and tuple(keys) == (0xA4, 0x45):
                state["rec"] = not state["rec"]
            elif mode == "hold" and tuple(keys) == (0xA4, 0x45):
                state["rec"] = True

        def up(keys):
            presses.append(("up", tuple(keys)))
            if mode == "hold" and tuple(keys) == (0xA4, 0x45):
                state["rec"] = False

        lst = FakeListener(lambda: "handy.exe" if state["rec"] else None)
        clock = {"t": 1000.0}

        def fake_sleep(s):
            clock["t"] += s
            if said and state["rec"] and lst.watching[-1:] == [True] and \
                    lst.last_speech_at == 0.0:
                lst.last_speech_at = clock["t"]

        cfg = {"transcribe": [0xA4, 0x45], "cancel": [0x1B], "mode": mode}
        seqs = iter([1, 2, 2, 2, 2, 2, 2])
        with mock.patch.object(handy, "running", return_value=True), \
                mock.patch.object(handy, "settings", return_value=cfg), \
                mock.patch.object(handy, "_down", side_effect=down), \
                mock.patch.object(handy, "_up", side_effect=up), \
                mock.patch.object(handy.time, "sleep", side_effect=fake_sleep), \
                mock.patch.object(handy.time, "monotonic", side_effect=lambda: clock["t"]), \
                mock.patch.object(handy.wispr.time, "sleep", side_effect=fake_sleep), \
                mock.patch.object(handy.wispr.time, "monotonic",
                                  side_effect=lambda: clock["t"]), \
                mock.patch.object(handy.wispr, "clipboard_seq",
                                  side_effect=lambda: next(seqs, 2)), \
                mock.patch.object(handy, "history_text", return_value=text), \
                mock.patch.object(handy.wispr, "front_target",
                                  return_value={"exe": "notepad.exe"}), \
                mock.patch.object(handy.wispr, "chat_app", return_value=None), \
                mock.patch.object(handy.wispr, "is_mail", return_value=False):
            out = handy.dictate(lst, cancel, clock=lambda: clock["t"])
        return out, presses, lst

    def test_tap_start_quiet_tap_stop(self):
        out, presses, lst = self.run_dictation()
        self.assertEqual(out, 'Handy typed: "hi there"')
        taps = [p for p in presses if p[1] == (0xA4, 0x45)]
        self.assertEqual(len(taps), 4)                    # two taps: start, stop
        self.assertEqual(lst.watching, [True, False])

    def test_nothing_said_cancels_with_its_key(self):
        out, presses, _ = self.run_dictation(said=False)
        self.assertIn("didn't hear anything", out)
        self.assertIn(("down", (0x1B,)), presses)

    def test_terminate_cancels(self):
        ev = threading.Event()
        ev.set()
        out, presses, _ = self.run_dictation(cancel=ev)
        self.assertEqual(out, "Cancelled the dictation.")
        self.assertIn(("down", (0x1B,)), presses)

    def test_hold_mode_keys_are_always_let_go(self):
        out, presses, _ = self.run_dictation(mode="hold")
        downs = sum(1 for p in presses if p == ("down", (0xA4, 0x45)))
        ups = sum(1 for p in presses if p == ("up", (0xA4, 0x45)))
        self.assertEqual((downs, ups), (1, 1))
        self.assertEqual(out, 'Handy typed: "hi there"')

    def test_no_mic_listener(self):
        self.assertIn("can't hear the mic", handy.dictate(None))


class HearingTest(unittest.TestCase):
    def setUp(self):
        # Never his real data/hearing.json: enable() reads it and turns saving on
        # (2026-11-27: with his mode set to local this test saw "local" at the start).
        self.was = hearing._mode
        self._tmp = tempfile.TemporaryDirectory()
        self._file = mock.patch.object(hearing, "FILE", Path(self._tmp.name) / "hearing.json")
        self._file.start()
        hearing._mode = "cloud"
        # No real game check: his PC may be running one (jarvis.games).
        self.game = [None]
        self._game = mock.patch.object(hearing, "_gaming", side_effect=lambda: self.game[0])
        self._game.start()
        hearing._said.clear()
        hearing.enable({})

    def tearDown(self):
        self._game.stop()
        hearing.enable({"cloud_while_gaming": True})
        hearing.disable()
        self._file.stop()
        self._tmp.cleanup()
        hearing._mode = self.was
        hearing.disable()

    def test_phrases(self):
        local = ("use local hearing", "switch hearing to Handy", "switch to local hearing",
                 "use Handy's model", "turn off ElevenLabs", "hearing on this PC",
                 "use offline hearing")
        for t in local:
            self.assertEqual(hearing.match(t), ("hearing", {"op": "local"}), t)
        for t in ("use ElevenLabs hearing again", "switch hearing back to cloud",
                  "use cloud hearing", "turn on ElevenLabs again"):
            self.assertEqual(hearing.match(t), ("hearing", {"op": "cloud"}), t)
        self.assertEqual(hearing.match("Use local earring."), ("hearing", {"op": "local"}))
        for t in ("use the earring", "use local ones", "use a local bakery", "use local ear buds"):
            self.assertIsNone(hearing.match(t), t)
        self.assertEqual(hearing.match("which hearing am I on"),
                         ("hearing", {"op": "status"}))
        for t in ("I can't hear you", "turn on the speaker", "open Handy",
                  "local news", "use the cloud"):
            self.assertIsNone(hearing.match(t), t)

    def test_switch_in_memory_only_in_tests(self):
        hearing.disable()                       # not enabled: never writes data/
        with mock.patch.object(hearing, "FILE", Path("Z:/never/hearing.json")):
            self.assertTrue(hearing.set_mode("local"))
            self.assertTrue(hearing.local_only())
            self.assertFalse(hearing.set_mode("local"))
            hearing.set_mode("cloud")
            self.assertFalse(hearing.local_only())

    def test_saved_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(hearing, "FILE", Path(tmp) / "hearing.json"):
            hearing.set_mode("local", save=True)
            hearing._mode = "cloud"
            hearing.enable({})
            self.assertEqual(hearing.mode(), "local")

    def test_scribe_steps_aside_when_local(self):
        from jarvis import scribe
        sc = scribe.Scribe.__new__(scribe.Scribe)
        sc._key = "k"
        sc._resume_seen = 0.0
        sc._rest_until = 0.0
        sc._clock = lambda: 10.0
        sc._lock = threading.Lock()
        with mock.patch.object(scribe.spend, "paused", return_value=False), \
                mock.patch.object(scribe.spend, "resumed_at", return_value=0.0):
            hearing._mode = "cloud"
            self.assertTrue(sc.available())
            hearing._mode = "local"
            self.assertFalse(sc.available())

    def test_plan_lines(self):
        hearing.disable()
        with mock.patch.object(hearing, "FILE", Path("Z:/never/hearing.json")):
            hearing._mode = "cloud"
            self.assertEqual(hearing.plan("hearing", {"op": "local"}).run(),
                             hearing.LOCAL_NOTE)
            self.assertIn("this PC", hearing.plan("hearing", {"op": "status"}).run())
            self.assertEqual(hearing.plan("hearing", {"op": "cloud"}).run(),
                             hearing.CLOUD_NOTE)

    # Design note: "when the game is running ... runs on the 11 labs model ... so that
    # it doesn't use my GPU only when the game is running. But rest every time ... local".
    def test_a_game_hands_local_hearing_to_elevenlabs(self):
        hearing._mode = "local"
        self.assertTrue(hearing.local_only())
        self.game[0] = "Counter-Strike 2"
        self.assertFalse(hearing.local_only())
        self.assertEqual(hearing.mode(), "local")          # his choice is kept
        self.game[0] = None
        self.assertTrue(hearing.local_only())

    def test_cloud_mode_never_looks_at_games(self):
        hearing._mode = "cloud"
        self.game[0] = "Counter-Strike 2"
        self.assertFalse(hearing.local_only())
        hearing._gaming.assert_not_called()

    def test_scribe_is_back_during_a_game(self):
        from jarvis import scribe
        sc = scribe.Scribe.__new__(scribe.Scribe)
        sc._key = "k"
        sc._resume_seen = 0.0
        sc._rest_until = 0.0
        sc._clock = lambda: 10.0
        sc._lock = threading.Lock()
        with mock.patch.object(scribe.spend, "paused", return_value=False),                 mock.patch.object(scribe.spend, "resumed_at", return_value=0.0):
            hearing._mode = "local"
            self.assertFalse(sc.available())
            self.game[0] = "Valorant"
            self.assertTrue(sc.available())

    def test_the_old_way_when_turned_off(self):
        hearing.enable({"cloud_while_gaming": "false"})
        hearing._mode = "local"
        self.game[0] = "Counter-Strike 2"
        self.assertTrue(hearing.local_only())
        self.assertIn("Parakeet", hearing.status_line())

    def test_status_says_what_is_hearing_now(self):
        hearing._mode = "local"
        self.assertIn("While a game runs I use ElevenLabs", hearing.status_line())
        self.game[0] = "Counter-Strike 2"
        line = hearing.status_line()
        self.assertIn("Counter-Strike 2 is running", line)
        self.assertNotIn("—", line)

    def test_one_log_line_per_change(self):
        hearing._mode = "local"
        with self.assertLogs("jarvis", level="INFO") as lg:
            hearing.local_only()
            self.game[0] = "Counter-Strike 2"
            for _ in range(5):
                hearing.local_only()
            self.game[0] = None
            for _ in range(5):
                hearing.local_only()
            hearing._said.setdefault("x", 1)
            import logging
            logging.getLogger("jarvis").info("end")
        lines = [m for m in lg.output if "hearing:" in m]
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("ElevenLabs hears you", lines[0])
        self.assertIn("back to hearing on this PC", lines[1])

    def test_telegram_voice_follows_it(self):
        from jarvis import tg_voice
        tg_voice.enable({})
        try:
            hearing._mode = "local"
            self.assertTrue(tg_voice._local_only())
            self.game[0] = "Counter-Strike 2"
            self.assertFalse(tg_voice._local_only())
        finally:
            tg_voice.disable()


if __name__ == "__main__":
    unittest.main()
