"""Stress: what breaks when a part Jarvis depends on fails (design note, rule 24):
the brain, Whisper, the media helper, and the data files (memory.json, settings.json,
ducked.json, claude_credit.json, the command and voice logs) being corrupt, locked or on a
full disk.

expectedFailure = a defect proven here and not fixed yet (remove the mark once fixed).
Temp folders only: never data/. Fakes only: no Claude, no servers, no windows or volume.
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import app as app_mod
from jarvis import credit, duck, listener, voicelog, whisper
from jarvis.memory import Memory
from jarvis.tools import Plan

from test_stress_helpers import (FakeBrain, FakeMedia, FakeTools, make_app, make_listener,
                                 quiet_logs, tone)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(app_mod.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        quiet_logs(self)

    def app(self, answer=("open_app", {"name": "youtube"}), special=None):
        return make_app(self.tmp.name, FakeBrain(answer), FakeTools(special))


def locked_memory(app):
    """memory.json can't be written: open in another program that locks it, antivirus,
    OneDrive, a full disk (Memory.save: tmp.replace raises PermissionError / OSError)."""
    app.memory.save = mock.Mock(side_effect=PermissionError(13, "Access is denied"))


class MemoryCantBeSavedTest(_Base):
    """Memory.note() runs inside the command (after the action, before a question is
    shown, between pausing and turning the sound back up). When memory.json can't be
    written, the exception escapes into the middle of those steps."""

    def test_sound_comes_back_up(self):
        # end_duck(pause=True): pause, memory.note (raised), command log, ducker.restore.
        app = self.app()
        locked_memory(app)
        app.duck_for_wake(strong=True)
        with mock.patch("jarvis.media.shared", return_value=FakeMedia()):
            listener.Listener._ended(app, said_nothing=True)   # 5 s of silence after a wake
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.restores, 1)      # was: 0, down until the 45 s watchdog

    def test_the_question_is_still_asked(self):
        # _ask_back set _pending, then memory.note raised: the question was never shown or
        # listened for, but stayed pending, so his next command (within 40 s) was read as
        # its answer; the duck stayed down (pending blocks end_duck).
        app = self.app(("video", {"vague": True}),
                       special={"video": lambda args, ran: Plan("", lambda: None,
                                                                ask="Which video?")})
        locked_memory(app)
        app.duck_for_wake(strong=True)
        app.handle("play a video", {"strong": True})
        self.assertIn("Which video?", app.overlay.messages())   # was: an error instead
        self.assertEqual(app.follow_up, "Which video?")

    def test_an_action_that_ran_isnt_reported_as_failed(self):
        app = self.app()
        locked_memory(app)
        app.handle("open youtube", {})
        self.assertEqual(app.tools.ran, ["open_app"])
        self.assertEqual(app.overlay.errors(), [])   # was: "Something went wrong..."

    def test_a_real_unwritable_file_never_raises_and_logs_once(self):
        # Not a fake save: the folder memory.json goes in is a file (as good as locked).
        blocker = Path(self.tmp.name) / "blocked"
        blocker.write_text("x", encoding="utf-8")
        m = Memory(blocker / "memory.json")
        with self.assertLogs("jarvis", "WARNING") as logs:
            for i in range(5):
                m.note(f"cmd {i}", "done")
            self.assertFalse(m.save())
        self.assertEqual(len(logs.records), 1)                     # once, not per command
        self.assertEqual(len(m.recent), 5)                         # still in use this run

    def test_notes_from_two_threads_at_once(self):
        # Rule 29: a wake ending (listener side) notes while an old command winds down.
        m = Memory(Path(self.tmp.name) / "memory.json")
        start = threading.Barrier(4)

        def worker(k):
            start.wait(5)
            for i in range(150):
                m.note(f"t{k} cmd {i}", "done")
        threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        saved = json.loads((Path(self.tmp.name) / "memory.json").read_text("utf-8"))
        self.assertEqual(len(saved["recent"]), 10)
        self.assertEqual(saved["recent"], list(Memory(m.path).recent))


class CorruptMemoryFileTest(unittest.TestCase):
    """Memory.__init__ does json.loads with no fallback, and Jarvis.__init__ builds it
    before the box exists: a memory.json he edited by hand ("one JSON file you can open
    and edit") with one typo, or a half-written one, stops Jarvis starting, and under
    pythonw nothing shows (Mistakes: print / crash invisible)."""

    BAD = {"not json": "{not json", "empty": "", "truncated": '{"facts": ["my movies',
           "a list": "[]", "null recent": '{"recent": null}',
           "binary": "\x00\x01\x02"}

    def test_jarvis_still_starts_and_keeps_his_file(self):
        quiet_logs(self)
        for name, content in self.BAD.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                path = Path(d) / "memory.json"
                path.write_text(content, encoding="utf-8")
                m = Memory(path)                          # was: JSONDecodeError etc.
                m.note("open youtube", "done")
                kept = [p.read_text(encoding="utf-8", errors="replace")
                        for p in Path(d).iterdir() if p.is_file()]
                self.assertIn(content, kept)              # his text isn't thrown away
                self.assertIn("memory.json.bad-", m.problem)       # said in the box
                self.assertEqual(Memory(path).recent[-1]["heard"], "open youtube")
                m.as_prompt()

    def test_the_good_parts_of_a_damaged_file_stay(self):
        quiet_logs(self)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "memory.json"
            path.write_text('﻿{"facts": ["my movies are on F"], "contacts": {"Mom": "98"},'
                            ' "recent": [{"t": "x", "heard": "a", "did": "b"}, 5, {"t": 1}],'
                            ' "last_video": 7}', encoding="utf-8")       # BOM from Notepad
            m = Memory(path)
            self.assertEqual(m.data["facts"], ["my movies are on F"])
            self.assertEqual(m.contact("mom"), "98")
            self.assertEqual([r["heard"] for r in m.recent], ["a"])
            self.assertEqual(m.data["last_video"], "")
            self.assertIn("last_video", m.problem)
            self.assertEqual(len(list(Path(d).glob("memory.json.bad-*"))), 1)
            m.as_prompt()
            ok = Memory(path)                     # the rewritten file is clean: no note
            ok.note("x", "y")
            self.assertIsNone(Memory(path).problem)

    def test_a_good_file_says_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "memory.json"
            Memory(path).note("open youtube", "done")
            self.assertIsNone(Memory(path).problem)
            self.assertEqual([p.name for p in Path(d).iterdir()], ["memory.json"])


class DuckFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "ducked.json"
        p = mock.patch.object(duck.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        quiet_logs(self)

    def test_a_wrong_shape_file_is_cleared_not_fatal(self):
        # Valid JSON, wrong shape (hand-edited, or a future format): recover() raised
        # AttributeError ('str' has no .get), the worker logged "duck job failed" at every
        # start and the file was never cleared.
        for content in ('{"exe": "brave.exe"}', '["brave.exe"]', "null", "{oops",
                        '[{"exe": "brave.exe", "ducked": 0.1, "original": 1, "t": "x"}]',
                        '[{"exe": 5, "ducked": 0.1, "original": 1}]',
                        '[{"exe": "brave.exe", "ducked": "NaN", "original": 1}]'):
            with self.subTest(content):
                self.file.write_text(content, encoding="utf-8")
                d = duck.Ducker(self.file, lister=lambda: [],        # Brave not running
                                sync=True, duck_to=0.15)
                d.recover()                               # was: raises
                self.assertFalse(self.file.exists())

    def test_a_good_entry_next_to_a_bad_one_is_kept(self):
        good = {"exe": "brave.exe", "ducked": 0.12, "original": 0.8, "t": duck.time.time()}
        self.file.write_text(json.dumps(["junk", good]), encoding="utf-8")
        duck.Ducker(self.file, lister=lambda: [], sync=True, duck_to=0.15).recover()
        self.assertEqual([e["exe"] for e in json.loads(self.file.read_text("utf-8"))],
                         ["brave.exe"])                   # Brave not running: kept

    def test_the_saved_level_survives_a_restore_that_couldnt_set_it(self):
        # The session went away while ducked (he closed the tab / Brave, Brave restarted
        # its audio process): every Get/SetMasterVolume fails, _do_restore skips it and
        # then deletes ducked.json anyway. Windows keeps Brave's own volume at 15% and
        # the next start has nothing to put back.
        class Vol:
            level, gone = 0.8, False

            def GetMasterVolume(self):
                if self.gone:
                    raise OSError("AUDCLNT_E_DEVICE_INVALIDATED")
                return self.level

            def SetMasterVolume(self, v, ctx):
                if self.gone:
                    raise OSError("AUDCLNT_E_DEVICE_INVALIDATED")
                self.level = v
        vol = Vol()
        d = duck.Ducker(self.file, lister=lambda: [("brave.exe", 10, 1, vol)], sync=True,
                        duck_to=0.15)
        d.duck()
        self.assertAlmostEqual(vol.level, 0.12)
        vol.gone = True
        d.restore()
        self.assertTrue(self.file.exists())               # was: deleted
        self.assertFalse(d.active)
        # Brave's sound comes back (Windows kept it at 15%): the next start puts it back.
        vol.gone = False
        duck.Ducker(self.file, lister=lambda: [("brave.exe", 11, 1, vol)], sync=True,
                    duck_to=0.15).recover()
        self.assertAlmostEqual(vol.level, 0.8)
        self.assertFalse(self.file.exists())

    def test_a_level_kept_from_before_is_put_back_by_the_next_duck(self):
        # Same, but Jarvis keeps running: the next "Hey Jarvis" over a video finds Brave
        # back at 15%, puts 0.8 back first, then turns it down and back up to 0.8.
        class Vol:
            level, gone = 0.8, False

            def GetMasterVolume(self):
                if self.gone:
                    raise OSError("AUDCLNT_E_DEVICE_INVALIDATED")
                return self.level

            def SetMasterVolume(self, v, ctx):
                if self.gone:
                    raise OSError("AUDCLNT_E_DEVICE_INVALIDATED")
                self.level = v
        vol = Vol()
        d = duck.Ducker(self.file, lister=lambda: [("brave.exe", 10, 1, vol)], sync=True,
                        duck_to=0.15)
        d.duck()
        vol.gone = True
        d.restore()
        vol.gone = False                                  # back, still at 0.12
        d.duck()
        self.assertAlmostEqual(vol.level, 0.12)
        d.restore()
        self.assertAlmostEqual(vol.level, 0.8)
        self.assertFalse(self.file.exists())


class CreditFileTest(unittest.TestCase):
    """credit.charge() runs inside every Claude call (cloud_brain._ask_model, after the
    answer came back). A wrong value in claude_credit.json makes it raise, the answer is
    thrown away and the local model's is used, every time, and the start-up check fails
    the same way (Claude off all session). Truncated files are fine (_load -> {})."""

    def test_charge_never_raises(self):
        quiet_logs(self)
        usage = SimpleNamespace(input_tokens=1000, output_tokens=50,
                                cache_read_input_tokens=0, cache_creation_input_tokens=0)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "claude_credit.json"
            with mock.patch.object(credit, "FILE", f):
                for content in ('{"balance": 5, "spent": null}',
                                '{"balance": 5, "spent": "0.5"}'):
                    with self.subTest(content):
                        f.write_text(content, encoding="utf-8")
                        credit.charge(usage)              # was: TypeError
                        self.assertIsNone(credit.remaining())     # unknown, not a crash
                        self.assertIsNone(credit.warning())
                        credit.mark_empty()
                        credit.clear_empty()


class SettingsFileTest(unittest.TestCase):
    def test_theme_is_remembered_even_after_a_corrupt_settings_file(self):
        # _save_theme read the old file first and gave up silently if it wasn't JSON,
        # so once settings.json was broken, "switch theme" was never remembered again.
        from jarvis import overlay
        quiet_logs(self)
        for bad in ("{oops", "[1, 2]", '"sui"', ""):
            with self.subTest(bad), tempfile.TemporaryDirectory() as d:
                f = Path(d) / "settings.json"
                f.write_text(bad, encoding="utf-8")
                with mock.patch.object(overlay, "_settings_file", return_value=f):
                    overlay._save_theme("sui")
                    self.assertEqual(overlay._saved_theme({}), "sui")   # was: "glass"
                    overlay._save_theme("glass")
                    self.assertEqual(overlay._saved_theme({}), "glass")
                self.assertEqual((Path(d) / "settings.json.bad").read_text(
                    encoding="utf-8"), bad)                  # his broken file is kept


class BrainDownTest(_Base):
    """What held up: Claude and the local model both failing."""

    def test_error_shown_sound_back_lock_free_and_logged(self):
        def down(text):
            raise RuntimeError("Claude isn't ready and there's no local model")
        app = self.app(down)
        app.duck_for_wake(strong=True)
        app.handle("open youtube", {"strong": True})
        self.assertTrue(app.overlay.errors())
        self.assertIsNone(app._duck)
        self.assertEqual(app.ducker.restores, 1)
        self.assertFalse(app._busy.locked())
        lines = Path(app.cfg["commands"]["log"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[-1])["heard"], "open youtube")
        # and the next command works
        app.brain.answer = ("open_app", {"name": "youtube"})
        app.handle("open youtube", {})
        self.assertEqual(app.tools.ran, ["open_app"])


class ClaudeFallbackLoggingTest(unittest.TestCase):
    """Claude failing for any reason falls back to the local answer. A bug in Jarvis's own
    code on that path (a TypeError...) must show in the log with its traceback, once per
    kind, not as one bare class name per command."""

    def test_traceback_once_per_kind(self):
        import sys
        import types
        from jarvis import cloud_brain
        fake = types.ModuleType("anthropic")
        fake.BadRequestError = type("BadRequestError", (Exception,), {})
        errors = iter([TypeError("bad arg"), TypeError("bad arg"), TimeoutError("slow"),
                       TimeoutError("slow")])

        class Client:
            messages = None

            def create(self, **req):
                raise next(errors)
        Client.messages = Client()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(sys.modules, {"anthropic": fake}), \
                mock.patch.object(credit, "FILE", Path(d) / "credit.json"):
            b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5"},
                                        client=Client.messages)
            b.backup = SimpleNamespace(decide=lambda *a, **k: ("media", {"action": "pause"}))
            with self.assertLogs("jarvis", "WARNING") as logs:
                for _ in range(4):
                    self.assertEqual(b.decide("pause", None), ("media", {"action": "pause"}))
        fails = [r for r in logs.records if "claude failed" in r.getMessage()]
        self.assertEqual([bool(r.exc_info) for r in fails], [True, False, True, False])
        self.assertIn("TypeError: bad arg", fails[0].getMessage())


class WhisperFailuresTest(_Base):
    def run_finish(self, transcribe, cfg, parakeet="open youtube"):
        app = self.app(lambda text: ("open_app", {"name": text}))
        lis = make_listener(app.overlay, parakeet=parakeet)
        app.whisper = SimpleNamespace(ready=True, cfg=cfg, transcribe=transcribe)
        handled = []
        real = app.handle
        app.handle = lambda text, meta=None: (handled.append(text), real(text, meta))
        lis._finish(tone(), "open you", app, "open you tube")
        return handled, lis

    def test_a_hung_whisper_falls_back_to_parakeet(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def hung(audio, timeout=None, language=None):
            release.wait(5)
            return "too late"
        handled, lis = self.run_finish(hung, {"timeout": 0.01, "hindi": False})
        self.assertEqual(handled, ["open youtube"])
        self.assertEqual(lis.state, "idle")

    def test_hindi_pass_failing_keeps_the_english_one(self):
        def tr(audio, timeout=None, language=None):
            if language == "hi":
                raise TimeoutError("hindi pass timed out")
            return "Open YouTube."
        handled, _ = self.run_finish(tr, {"timeout": 0.5, "hindi": True})
        self.assertEqual(handled, ["Open YouTube."])

    def test_whisper_server_errors_fall_back(self):
        def err(audio, timeout=None, language=None):
            raise ConnectionError("whisper-server is gone")
        handled, _ = self.run_finish(err, {"timeout": 0.5, "hindi": True})
        self.assertEqual(handled, ["open youtube"])


class WhisperNonSpeechTagsTest(unittest.TestCase):
    """Plausible, not seen live yet: whisper.cpp writes "[BLANK_AUDIO]" for silence and
    Whisper writes "[Music]" / "(upbeat music)" for music (a turned-down video). Those
    pass looks_made_up, so _pick_hearing takes them over Parakeet's real words (or an
    empty Parakeet), the box shows them as what he said, and a sure wake followed by
    nothing is no longer 'said nothing' (rule 18: that should pause)."""

    def test_non_speech_tags_count_as_made_up(self):
        for tag in ("[BLANK_AUDIO]", "[Music]", "(upbeat music)", "[MUSIC PLAYING]",
                    "(silence)", "Thank you. Thank you.", "♪ ♪", "[Music] Thank you."):
            with self.subTest(tag):
                self.assertTrue(whisper.looks_made_up(tag))
        self.assertEqual(listener.Listener._pick_hearing("[BLANK_AUDIO]", "", "")[0], "")
        self.assertEqual(listener.Listener._pick_hearing("[Music]", "play sidemen", "")[0],
                         "play sidemen")
        for real in ("[Music] play the Sidemen video", "Play Love Story (Taylor's Version)",
                     "bye Jarvis", "Thank you Jarvis, play it"):
            with self.subTest(real):
                self.assertFalse(whisper.looks_made_up(real))


class LogsCantBeWrittenTest(_Base):
    """What held up: the command log and the voice log failing never stop a command."""

    def test_command_log_path_unwritable(self):
        app = self.app()
        app.cfg["commands"]["log"] = self.tmp.name           # a folder: open() fails
        app.handle("open youtube", {})
        self.assertEqual(app.tools.ran, ["open_app"])
        self.assertEqual(app.overlay.errors(), [])

    def test_voice_log_disk_full(self):
        app = self.app()
        lis = make_listener(app.overlay)
        lis.voicelog = voicelog.VoiceLog(Path(self.tmp.name) / "vl", sync=True)
        with mock.patch.object(voicelog, "_write_wav",
                               side_effect=OSError(28, "No space left on device")):
            lis._finish(tone(), "open you", app, "open youtube")
        self.assertEqual(app.tools.ran, ["open_app"])
        self.assertFalse((Path(self.tmp.name) / "vl" / "index.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
