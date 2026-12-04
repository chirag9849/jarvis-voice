"""2026-11-17, owner: "I can't make it full screen, click it yourself" must never happen;
false wakes from his own talk; pausing over a video was hard. Tests for the key and
window actions, the "not for me" path, the refusal retry, the mic-in-use check and the
wake word learning from real use."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import brain, control, tools, wakelearn
from jarvis.voiceid import VoiceID


class KeySafetyTest(unittest.TestCase):
    def test_shortcuts_parse(self):
        ok = {"f": ([], "f"), "F": ([], "f"), "shift+n": (["shift"], "n"),
              ">": (["shift"], "."), "Shift + >": (["shift"], "."),
              "Ctrl+Right": (["ctrl"], "right"), "Right Arrow": ([], "rightarrow"),
              "Esc key": ([], "esc"), "ctrl+plus": (["ctrl"], "plus"), "f11": ([], "f11"),
              "alt+left": (["alt"], "left"), "0": ([], "0"), "space": ([], "space")}
        for keys, want in ok.items():
            self.assertEqual(control.validate_keys("youtube", keys), want, keys)

    def test_dangerous_keys_refused(self):
        for keys in ("enter", "ctrl+enter", "shift+enter", "delete", "backspace",
                     "ctrl+shift+delete", "alt+f4", "ctrl+w", "Ctrl + W", "ctrl+f4",
                     "ctrl+q", "ctrl+shift+w", "ctrl+p", "ctrl+v", "ctrl+x", "alt", "win",
                     "win+d", "ctrl+s", "hello", "", "ctrl+alt+del"):
            with self.assertRaises(control.BadKeys, msg=keys):
                control.validate_keys("youtube", keys)
        # Spotify's own shuffle shortcut is ctrl+s; only there.
        self.assertEqual(control.validate_keys("spotify", "ctrl+s"), (["ctrl"], "s"))

    def test_bad_keys_become_a_visible_error(self):
        t = tools.Tools.__new__(tools.Tools)
        with self.assertRaises(tools.ToolError):
            t.plan("app_control", {"app": "brave", "action": "other", "keys": "ctrl+w"})
        with self.assertRaises(tools.ToolError):                         # not an allowed app
            t.plan("app_control", {"app": "whatsapp", "action": "other", "keys": "enter"})
        with self.assertRaises(tools.ToolError):
            t.plan("app_control", {"app": "spotify", "action": "full_screen"})
        plan = t.plan("app_control", {"app": "youtube", "action": "back", "seconds": 30})
        self.assertIn("back 30 s", plan.label)

    def test_actions_map_to_each_apps_own_keys(self):
        self.assertEqual(control.resolve("youtube", "full_screen"), ([], "f", 1))
        self.assertEqual(control.resolve("brave", "full_screen"), ([], "f11", 1))
        self.assertEqual(control.resolve("youtube", "back", 30), ([], "j", 3))
        self.assertEqual(control.resolve("video player", "forward", 120), (["alt"], "right", 12))
        self.assertEqual(control.resolve("youtube", "forward", 3600)[2],
                         control.MAX_SEEK_PRESSES)
        self.assertEqual(control.resolve("spotify", "shuffle"), (["ctrl"], "s", 1))
        for app, table in control.ACTIONS.items():          # every built-in key is allowed
            for action in table:
                control.resolve(app, action, 20)

    def test_full_screen_is_not_toggled_the_wrong_way(self):
        with mock.patch.object(control, "target_window", return_value=9),                 mock.patch.object(control, "_is_full", return_value=True),                 mock.patch.object(control, "_press") as press,                 mock.patch.object(control.user32, "GetForegroundWindow", return_value=9):
            self.assertEqual(control.app_control("youtube", "full_screen"),
                             "It's already full screen.")
            press.assert_not_called()
            control.app_control("youtube", "exit_full_screen")
            self.assertEqual(press.call_args_list[0].args[2], "esc")
            self.assertEqual(press.call_args_list[1].args[2], "f11")   # still full: F11 mode

    def test_keys_stop_if_another_window_comes_in_front(self):
        fake = mock.Mock()
        fake.GetForegroundWindow.side_effect = [111, 222]
        with mock.patch.object(control, "user32", fake):
            with self.assertRaises(RuntimeError):
                control._press(111, ["shift"], "n", 2)
        # Shift was pressed once and released once: never left held down.
        downs = [c for c in fake.keybd_event.call_args_list if c.args[0] == 0x10]
        self.assertEqual([c.args[2] for c in downs], [0, 2])

    def test_modifiers_released_even_on_failure(self):
        fake = mock.Mock()
        fake.GetForegroundWindow.return_value = 111
        calls = []

        def keybd(vk, scan, flags, extra):
            calls.append((vk, flags))
            if vk == ord("N") and flags == 0:
                raise OSError("boom")
        fake.keybd_event.side_effect = keybd
        with mock.patch.object(control, "user32", fake):
            with self.assertRaises(OSError):
                control._press(111, ["ctrl", "shift"], "n", 1)
        self.assertIn((0x10, 2), calls)
        self.assertIn((0x11, 2), calls)


class WindowTest(unittest.TestCase):
    def test_desktop_is_not_a_window_to_minimize(self):
        fake = mock.Mock()
        fake.GetForegroundWindow.return_value = 5

        def cls(hwnd, buf, n):
            buf.value = "Progman"
        fake.GetClassNameW.side_effect = cls
        with mock.patch.object(control, "user32", fake):
            self.assertIsNone(control.find_window(""))
            with self.assertRaises(RuntimeError):
                control.window("minimize", "")


class RefusalAndIgnoreTest(unittest.TestCase):
    def test_refusal_of_doable_things_is_retried(self):
        said = "I can't control the browser to make the video full screen. You'll need to " \
               "click the full screen button in the YouTube player yourself."
        self.assertTrue(brain.refuses_doable("Full screen the YouTube video.", "answer",
                                             {"text": said}))
        self.assertFalse(brain.refuses_doable("delete my downloads", "answer",
                                              {"text": "I can't delete anything."}))
        self.assertFalse(brain.refuses_doable("shut down my laptop", "answer",
                                              {"text": "I can't turn off the computer."}))
        self.assertFalse(brain.refuses_doable("what time is it", "answer",
                                              {"text": "It's 5 PM."}))

    def test_decide_asks_again_once(self):
        b = brain.Brain.__new__(brain.Brain)
        answers = [("answer", {"text": "I can't do that, click it yourself."}),
                   ("app_control", {"app": "youtube", "action": "full_screen"})]
        prompts = []

        def ask(prompt, text, **kw):
            prompts.append(prompt)
            return answers[len(prompts) - 1]
        b._ask_model = ask
        self.assertEqual(b.decide("make it full screen", None)[0], "app_control")
        self.assertEqual(len(prompts), 2)
        self.assertIn("app_control", prompts[1])
        # Closing a tab is the owner's easier tier since 2026-11-18 (screen_task, after
        # "allowed, allowed"): a "can't" is retried. Deleting stays refused.
        self.assertTrue(brain.refuses_doable("close this tab", "answer",
                                             {"text": "I can't close tabs."}))
        self.assertFalse(brain.refuses_doable("delete this tab's history", "answer",
                                              {"text": "I can't delete things."}))

    def test_not_understood_is_ignored_not_asked(self):
        for q in ("Sorry, I didn't catch that. Say it again?",
                  "Sorry, I still didn't catch that. What would you like me to do?",
                  "What would you like me to do? Play music, continue the YouTube video?"):
            self.assertEqual(brain.sanity_check("yeah", "ask", {"question": q}),
                             ("ignore", {}))
        self.assertEqual(brain.sanity_check("play a video", "ask",
                                            {"question": "Which video, and from where?"})[0],
                         "ask")

    def test_app_ignores_quietly_and_never_listens_after(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
                 "overlay": {"hold_ms": 0}}
        a.brain = mock.Mock()
        a.brain.decide.return_value = ("ignore", {})
        a.tools = tools.Tools.__new__(tools.Tools)
        a.overlay = mock.Mock()
        a.memory = mock.Mock()
        a._ctx = {"done": mock.Mock(wait=lambda t: True), "text": None}
        a._cancel = mock.Mock(is_set=lambda: False)
        a.follow_up = None
        a.dry_run = True
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._decide_and_act("so then he told me the whole thing", 0, None, entry)
        self.assertEqual(entry["outcome"], "ignored")
        self.assertIsNone(a.follow_up)

    def test_an_unsure_wake_shows_no_words_and_no_didnt_catch_that(self):
        # 2026-11-17 22:55: "talking amongst each other ... it's still picking it up a
        # few times and then writing some words".
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
                 "overlay": {"hold_ms": 0}}
        a.brain = mock.Mock()
        a.brain.decide.return_value = ("ignore", {})
        a.tools = tools.Tools.__new__(tools.Tools)
        a.overlay = mock.Mock()
        a.memory = mock.Mock()
        a._ctx = {"done": mock.Mock(wait=lambda t: True), "text": None}
        a._cancel = mock.Mock(is_set=lambda: False)
        a.follow_up = None
        a.dry_run = True
        for unsure, words, said in ((True, None, False), (False, "I think", True)):
            a.overlay.reset_mock()
            with mock.patch.object(app_mod.time, "sleep"):
                a._decide_and_act("I think", 0, None, {},
                                  {"strong": True, "unsure": unsure})
            a.overlay.thinking.assert_called_once_with(words)
            self.assertEqual(any(c.args[:1] == ("Didn't catch that.",)
                                 for c in a.overlay.message.call_args_list), said)


class ChoosingWhatVsHowTest(unittest.TestCase):
    """Bench 2026-11-17: the new app_control action took over video requests."""

    def test_naming_something_to_play_is_a_video_request(self):
        S = brain.sanity_check
        self.assertEqual(S("can you put on that impractical jokers thing again", "app_control",
                           {"app": "brave", "action": "previous"}),
                         ("video", {"query": "impractical jokers", "vague": False}))
        self.assertEqual(S("play that song from the sidemen video", "app_control",
                           {"app": "brave", "action": "audio_track"})[1]["query"], "sidemen")

    def test_how_requests_stay(self):
        S = brain.sanity_check
        for said, args in (("play the next video", {"app": "youtube", "action": "next"}),
                           ("play it faster", {"app": "youtube", "action": "faster"}),
                           ("play this in full screen", {"app": "youtube",
                                                         "action": "full_screen"}),
                           ("play the video in theatre mode", {"app": "youtube",
                                                               "action": "theatre"}),
                           ("go back 30 seconds", {"app": "youtube", "action": "back",
                                                   "seconds": 30})):
            self.assertEqual(S(said, "app_control", dict(args))[0], "app_control", said)

    def test_a_file_name_is_not_a_youtube_search(self):
        self.assertEqual(brain.sanity_check("play the video I was just watching",
                                            "youtube_play",
                                            {"query": "Modern Family S02E05.mkv"}),
                         ("video", {"query": "", "vague": True}))


class ResumeAfterWakePauseTest(unittest.TestCase):
    def app(self, playing=False):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.dry_run = False
        a.tools = mock.Mock()
        a.listener = SimpleNamespace(pc_sound=SimpleNamespace(media_playing=lambda: playing))
        a._wake_paused_at = 0.0
        a._wake_paused = None            # paused with the media key (helper unavailable)
        return a, app_mod

    def test_never_the_media_key_when_nothing_known_was_paused(self):
        # 2026-11-17 19:01:40: with nothing listed as playing, the media key went out;
        # on this PC it reaches a headphone keep-alive, or starts something.
        a, app_mod = self.app()
        a._wake_paused_at = app_mod.time.monotonic() - 5
        with mock.patch.object(app_mod.time, "sleep"), mock.patch.object(tools, "_tap") as tap:
            self.assertFalse(a._resume_after("app_control",
                                             {"app": "youtube", "action": "full_screen"}, None))
        tap.assert_not_called()
        self.assertEqual(a._wake_paused_at, 0.0)          # only once

    def test_resumes_exactly_what_was_paused(self):
        from jarvis import media
        a, app_mod = self.app()
        a._wake_paused_at = app_mod.time.monotonic() - 5
        paused = [media.Session("Brave", "Paused", "Netflix")]
        a._wake_paused = paused
        fake = mock.Mock()
        fake.resume.return_value = 1
        with mock.patch.object(app_mod.time, "sleep"), \
                mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(tools, "_tap") as tap:
            self.assertTrue(a._resume_after("app_control",
                                            {"app": "netflix", "action": "full_screen"}, None))
        fake.resume.assert_called_once_with(paused)
        tap.assert_not_called()                     # never the media key when it worked
        self.assertIsNone(a._wake_paused)           # used once

    def test_not_after_other_commands_or_late_or_when_playing(self):
        a, app_mod = self.app()
        now = app_mod.time.monotonic()
        with mock.patch.object(app_mod.time, "sleep"):
            a._wake_paused_at = now - 5
            self.assertFalse(a._resume_after("whatsapp_open", {}, None))
            a._wake_paused_at = now - 5
            self.assertFalse(a._resume_after("app_control", {"app": "brave",
                                                             "action": "zoom_in"}, None))
            a._wake_paused_at = now - 120
            self.assertFalse(a._resume_after("app_control", {"app": "youtube",
                                                             "action": "forward"}, None))
            a._wake_paused_at = now - 5
            self.assertFalse(a._resume_after("app_control", {"app": "youtube",
                                                             "action": "forward"},
                                             "No YouTube video is open in Brave."))
            b, _ = self.app(playing=True)                  # e.g. "next video" auto-plays
            b._wake_paused_at = now - 5
            self.assertFalse(b._resume_after("app_control", {"app": "youtube",
                                                             "action": "next"}, None))
        a.tools.plan.assert_not_called()


class PlaybackVoiceFloorTest(unittest.TestCase):
    def test_personal_catch_skips_the_floor_only_with_voice_check_off(self):
        v = VoiceID.__new__(VoiceID)
        v.cfg = {"enabled": False, "strong_wake": 0.75, "floor_while_playing": 0.6}
        v.wake_ref = v.cmd_ref = object()
        v.threshold, v.wake_floor = 0.63, 0.42
        self.assertFalse(v.wake_is_plausible(0.57, pc_playing=True))           # 17:13 live
        self.assertTrue(v.wake_is_plausible(0.57, pc_playing=True, by_personal=True))
        v.cfg["enabled"] = True
        self.assertFalse(v.wake_is_plausible(0.57, pc_playing=True, by_personal=True))


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class LiveLearnerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.L = wakelearn.LiveLearner(Path(self.dir.name), clock=self.clock)
        self.f = np.ones(wakelearn.DIM, np.float32)

    def tearDown(self):
        self.dir.cleanup()

    def run_steps(self, seconds, personal=0.5, stock=0.0, taken=False):
        for _ in range(int(seconds / 0.08)):
            self.clock.t += 0.08
            self.L.observe(self.f, personal, stock, stock, 0.98, mic_taken=taken)

    def test_talk_is_kept_after_the_wait(self):
        self.run_steps(5)
        self.assertEqual(len(self.L._neg), 0)          # not yet: a wake could still follow
        self.run_steps(15, personal=0.0)
        self.assertGreater(len(self.L._neg), 10)

    def test_talk_before_a_wake_is_dropped(self):
        self.run_steps(5)                               # e.g. a missed "Hey Jarvis"...
        self.L.woke()                                   # ...then the owner says it again
        self.L.outcome("pos")
        self.run_steps(20, personal=0.0)
        self.assertEqual(len(self.L._neg), 0)
        self.assertEqual(len(self.L._pos), 3)          # the wake's own windows

    def test_plain_silence_and_strong_stock_teach_nothing(self):
        self.run_steps(5, personal=0.01)
        self.run_steps(5, personal=0.5, stock=0.2)
        self.run_steps(15, personal=0.0)
        self.assertEqual(len(self.L._neg), 0)

    def test_dictation_is_talk_unless_it_sounds_like_the_wake_word(self):
        # 2026-11-17 22:55: he dictates about Jarvis and says "Hey Jarvis" in it; those
        # windows kept as talk made every retrain fail. Below the trigger it's talk.
        self.run_steps(3, personal=0.99, stock=0.01, taken=True)
        self.run_steps(15, personal=0.0)
        self.assertEqual(len(self.L._neg), 0)
        self.run_steps(3, personal=0.6, stock=0.01, taken=True)
        self.run_steps(15, personal=0.0)
        self.assertGreater(len(self.L._neg), 5)

    def test_ignored_wake_is_false_unless_retried(self):
        self.run_steps(1, personal=0.0)
        self.L.woke()
        self.L.outcome("neg?")
        self.run_steps(25, personal=0.0)
        self.assertEqual(len(self.L._neg), 3)
        # Retried within 20 s: it was probably meant, so it's dropped.
        self.L._neg.clear()
        self.L.woke()
        self.L.outcome("neg?")
        self.run_steps(5, personal=0.0)
        self.L.woke()
        self.L.outcome(None)
        self.run_steps(25, personal=0.0)
        self.assertEqual(len(self.L._neg), 0)

    def test_saved_and_loaded(self):
        self.run_steps(5)
        self.run_steps(15, personal=0.0)
        self.L.woke()
        self.L.outcome("pos")
        self.L.flush(wait=True)
        files = list(Path(self.dir.name).glob("live_*.npz"))
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r"_n\d+_p1\.npz$")
        live = wakelearn.load_live(Path(self.dir.name))
        self.assertEqual(live["pos"].shape, (3, wakelearn.DIM))
        self.assertGreater(len(live["neg"]), 10)
        self.assertGreater(live["idle_s"], 15)
        (Path(self.dir.name) / "live_broken_n1_p0.npz").write_bytes(b"not a file")
        self.assertEqual(len(wakelearn.load_live(Path(self.dir.name))["pos"]), 3)

    def test_nothing_to_save_keeps_idle_time(self):
        self.run_steps(2, personal=0.0)
        self.L.flush(wait=True)
        self.assertEqual(list(Path(self.dir.name).glob("live_*")), [])
        self.assertGreater(self.L._idle_s, 1.5)


class RetrainDueTest(unittest.TestCase):
    def test_due_only_with_enough_new_data_and_not_too_often(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            model = d / "model.npz"
            model.write_bytes(b"x")
            import os
            import time
            old = time.time() - 100
            os.utime(model, (old, old))
            with mock.patch.object(wakelearn, "LIVE_DIR", d), \
                    mock.patch.object(wakelearn, "STATE_FILE", d / "retrain.json"):
                self.assertFalse(wakelearn.retrain_due(model))
                (d / "live_20261117-180000_n700_p0.npz").write_bytes(b"x")
                self.assertTrue(wakelearn.retrain_due(model))
                wakelearn.note_attempt()
                self.assertFalse(wakelearn.retrain_due(model))     # tried just now


class MicTakenTest(unittest.TestCase):
    def test_grace_after_the_other_app_stops(self):
        from jarvis.pcaudio import OutputMeter
        import time
        m = OutputMeter()
        self.assertIsNone(m.mic_taken())
        m._mic_app, m._mic_until = "Wispr Flow", time.monotonic() + 1.0
        self.assertEqual(m.mic_taken(), "Wispr Flow")
        m._mic_until = time.monotonic() - 0.1
        self.assertIsNone(m.mic_taken())

    def test_a_call_never_blocks_dictation_does(self):
        # 2026-11-18 19:09: three "Hey Jarvis" in a Google Meet (Brave) were ignored.
        from jarvis.pcaudio import is_dictation, pick_mic_apps
        for app in ("Wispr Flow", "claude", "TextInputHost", "VoiceAccess"):
            self.assertTrue(is_dictation(app), app)
        for app in ("brave", "chrome", "Zoom", "ms-teams", "Discord", "WhatsApp", "", None):
            self.assertFalse(is_dictation(app), app)
        self.assertEqual(pick_mic_apps(["brave"]), (None, "brave"))
        self.assertEqual(pick_mic_apps(["brave", "Wispr Flow"]), ("Wispr Flow", "brave"))
        self.assertEqual(pick_mic_apps([]), (None, None))


class InFrontTest(unittest.TestCase):
    def test_context_line(self):
        fake = mock.Mock()
        fake.GetForegroundWindow.return_value = 7

        def title(hwnd, buf, n):
            buf.value = "Impractical Jokers: YouTuber Edition (Ft. KSI) - YouTube - Brave"
        fake.GetWindowTextW.side_effect = title
        with mock.patch.object(control, "user32", fake), \
                mock.patch.object(control, "_exe", return_value="brave.exe"):
            line = control.in_front()
        self.assertEqual(line, "In front: Brave (YouTube), Impractical Jokers: YouTuber "
                               "Edition (Ft. KSI).")


if __name__ == "__main__":
    unittest.main()
