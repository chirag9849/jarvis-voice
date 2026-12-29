"""The coordinator's wiring of the 2026-11-20 feature modules (jarvis.extras,
jarvis.apphooks, app.py): routing before Claude, after Claude, module answers, the held
box, away mode, the phone allowlist. Fake modules, fake app parts: nothing real."""
import sys
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import apphooks, extras
from jarvis.tools import Confirm, Plan, Question

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_screen_tiers import make_app  # noqa: E402


def fake_module(name, actions, phrase=None, loose=None, result="Done it."):
    m = types.ModuleType(f"jarvis.{name}")
    m.ACTIONS = frozenset(actions)
    m.COMMANDS = []
    m.DEFAULTS = {"x": 1}
    m.calls = []
    act = sorted(actions)[0]
    m.match = lambda text, alt=None: (act, {"t": text}) if phrase and phrase in text.lower() \
        else None
    m.asks = lambda text: (act, {"loose": text}) if loose and loose in text.lower() else None
    m.plan = lambda n, a: Plan(f"{name} {n}", lambda: result) if n in m.ACTIONS else None
    m.enable = lambda cfg, hooks=None: m.calls.append(("enable", cfg, hooks))
    m.start = lambda hooks: m.calls.append(("start", hooks))
    m.stop = lambda: m.calls.append(("stop",))
    return m


class Modules:
    """Patch jarvis.extras to use these fake modules (and be on)."""

    def __init__(self, *mods, on=True):
        self.mods = mods
        self.on = on

    def __enter__(self):
        names = tuple(m.__name__.split(".")[-1] for m in self.mods)
        self.p = [mock.patch.object(extras, "MODULES", names),
                  mock.patch.dict(extras._loaded, {n: m for n, m in zip(names, self.mods)},
                                  clear=True),
                  mock.patch.object(extras, "_failed", set()),
                  mock.patch.object(extras, "_on", self.on)]
        for p in self.p:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.p):
            p.stop()


class RouterTest(unittest.TestCase):
    def test_off_until_enabled(self):
        t = fake_module("timers", {"timer"}, phrase="timer")
        with Modules(t, on=False):
            self.assertIsNone(extras.match("set a 5 minute timer"))

    def test_first_module_wins_and_plan_dispatches(self):
        a = fake_module("routines", {"routine"}, phrase="movie time")
        b = fake_module("timers", {"timer"}, phrase="time")
        with Modules(a, b):
            self.assertEqual(extras.match("movie time")[0], "routine")
            self.assertEqual(extras.match("set a timer")[0], "timer")
            self.assertIsNone(extras.match("open netflix"))
            self.assertEqual(extras.plan("timer", {}).run(), "Done it.")
            self.assertIsNone(extras.plan("youtube_play", {}))
            self.assertEqual(extras.actions(), {"routine", "timer"})

    def test_a_misheard_word_in_the_second_hearing_is_not_a_veto(self):
        # 2026-11-20 18:04: "Pair my Telegram." / "Bear my telegram." went to Claude 3 times.
        from jarvis import telegram_link
        with Modules(telegram_link):
            for main, alt in (("Pair my Telegram.", "Bear my telegram."),
                              ("Payeer, myTelegram.", "Pair my telegram."),
                              ("Play my Telegram.", "- Pair my telegram.")):
                self.assertEqual(extras.match(main, alt), ("telegram", {"op": "pair"}),
                                 (main, alt))
            # A different sentence still vetoes it (a design rule).
            self.assertIsNone(extras.match("Pair my Telegram.", "How was the pretty account?"))

    def test_close_hearings(self):
        self.assertTrue(extras.close_hearings("ring my phone", "bring my phone"))
        self.assertFalse(extras.close_hearings("pause the video", "How was the pretty account?"))
        self.assertFalse(extras.close_hearings("set a 10 minute timer", ""))

    def test_a_broken_module_is_skipped(self):
        bad = fake_module("brief", {"brief"})
        bad.match = mock.Mock(side_effect=RuntimeError("boom"))
        good = fake_module("timers", {"timer"}, phrase="timer")
        with Modules(bad, good):
            self.assertEqual(extras.match("a timer")[0], "timer")

    def test_enable_start_stop_and_settings(self):
        t = fake_module("timers", {"timer"})
        off = fake_module("phone", {"phone"})
        hooks = object()
        with Modules(t, off, on=False):
            started = extras.enable_all({"timers": {"x": 2}, "phone": {"enabled": False}},
                                        hooks)
            self.assertEqual(started, ["timers"])
            self.assertEqual(t.calls[0], ("enable", {"x": 2, "browser": None, "model": "claude-haiku-5-5"}, hooks))
            self.assertEqual(t.calls[1], ("start", hooks))
            self.assertEqual(off.calls, [])
            self.assertTrue(extras.enabled())
            extras.stop_all()
            self.assertEqual(t.calls[-1], ("stop",))
            self.assertFalse(extras.enabled())

    def test_his_browser_beats_a_modules_own_default(self):
        # calevent opened Brave on a PC where another browser was chosen.
        cal, own = fake_module("calevent", {"calendar_event"}), fake_module("summarize", {"summarize"})
        cal.DEFAULTS = own.DEFAULTS = {"browser": "brave.exe"}
        with Modules(cal, own, on=False):
            extras.enable_all({"general": {"browser": "chrome.exe"},
                               "summarize": {"browser": "edge.exe"}}, object(), start=False)
            self.assertEqual(cal.calls[0][1]["browser"], "chrome.exe")
            self.assertEqual(own.calls[0][1]["browser"], "edge.exe")
            extras.stop_all()


class DryRunModulesTest(unittest.TestCase):
    """--dry-run decides with the feature modules but starts none of their threads
    (2026-12-02: the README's first try sent "tell me all commands" to Claude)."""

    def test_enable_without_start(self):
        t = fake_module("timers", {"timer"}, phrase="timer")
        with Modules(t, on=False):
            started = extras.enable_all({}, object(), start=False)
            self.assertEqual(started, ["timers"])
            self.assertEqual([c[0] for c in t.calls], ["enable"])
            self.assertEqual(extras.match("a timer")[0], "timer")
            extras.stop_all()

    def test_the_startup_code_enables_them_in_a_dry_run(self):
        import inspect
        from jarvis import app as app_mod
        src = inspect.getsource(app_mod.Jarvis._startup)
        self.assertIn("enable_all(self.cfg, self.hooks, start=False)", src)


def app_with_extras(decision=("answer", {"text": "Hi."})):
    a, mod = make_app(decision)
    a.extras_on = True
    a.memory.recent = []
    a._run_plan = mock.Mock(side_effect=lambda plan, *x, **k: plan.run())
    a._resume_after = mock.Mock(return_value=False)
    a._ran = mock.Mock()
    a._pace = mock.Mock(return_value=(0.0, 0.0))
    a._take_agent_report = mock.Mock()
    a._feed_second_brain = mock.Mock()
    a.tools.plan = mock.Mock(side_effect=lambda n, args: Plan(n, lambda: f"tool {n}"))
    return a, mod


def decide(a, mod, text, meta=None, pending=None):
    entry = {}
    with mock.patch.object(mod.time, "sleep"):
        a._decide_and_act(text, 0, pending, entry, dict({"strong": True}, **(meta or {})))
    return entry


class AppRoutingTest(unittest.TestCase):
    def test_feature_phrase_runs_before_claude(self):
        t = fake_module("timers", {"timer"}, phrase="timer", result="Timer set.")
        a, mod = app_with_extras()
        with Modules(t):
            entry = decide(a, mod, "set a 10 minute timer")
        a.brain.decide.assert_not_called()
        self.assertEqual((entry["tool"], entry["lane"]), ("timer", "feature"))
        self.assertEqual(entry["outcome"], "done: Timer set.")

    def test_quiet_after_an_unsure_wake(self):
        t = fake_module("timers", {"timer"}, phrase="timer")
        a, mod = app_with_extras()
        with Modules(t):
            entry = decide(a, mod, "set a 10 minute timer", {"unsure": True})
        self.assertEqual(entry["tool"], "ignore")
        self.assertEqual(entry["model_said"][0], "timer")

    def test_not_while_answering_a_question(self):
        t = fake_module("timers", {"timer"}, phrase="timer")
        a, mod = app_with_extras(("answer", {"text": "ok"}))
        with Modules(t):
            decide(a, mod, "the timer one", pending={"question": "Which?", "request": "x",
                                                     "at": 0.0})
        a.brain.decide.assert_called_once()

    def test_after_claude_cant_the_module_takes_it(self):
        t = fake_module("timers", {"timer"}, loose="pasta", result="Timer set.")
        a, mod = app_with_extras(("answer", {"text": "I can't set timers."}))
        with Modules(t):
            entry = decide(a, mod, "uh can you time my pasta for ten")
        a.brain.decide.assert_called_once()
        self.assertEqual(entry["tool"], "timer")
        self.assertEqual(entry["model_said"][0], "answer")

    def test_off_when_the_app_never_started_them(self):
        t = fake_module("timers", {"timer"}, phrase="timer")
        a, mod = app_with_extras()
        a.extras_on = False
        with Modules(t):
            decide(a, mod, "set a 10 minute timer")
        a.brain.decide.assert_called_once()

    def test_a_question_with_its_own_answer_handler(self):
        answers = []

        def on_answer(text):
            answers.append(text)
            return "Saved it." if "save" in text else None

        a, mod = app_with_extras()
        a._ask_back = mod.Jarvis._ask_back.__get__(a)
        a._flash = mock.Mock()
        a.overlay = mock.Mock()
        a.memory = mock.Mock()
        a._ask_back("movie time, do X", "Save it?", None, {}, on_answer=on_answer)
        pending = a._pending
        self.assertIs(pending["on_answer"], on_answer)
        entry = {}
        self.assertTrue(a._answer_module("save it", pending, entry, {}))
        a._flash.assert_called_once()
        self.assertEqual(entry["outcome"], "done: Saved it.")
        self.assertFalse(a._answer_module("open youtube", pending, {}, {}))
        self.assertEqual(answers, ["save it", "open youtube"])


class InputHoldTest(unittest.TestCase):
    def bare(self, away=False):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._stopping, a.follow_up = False, None
        a._busy = threading.Lock()
        a._handle_done = True
        a.listener = SimpleNamespace(state="idle", stop_for_input=mock.Mock(),
                                     pc_sound=SimpleNamespace(mic_taken=lambda: None))
        a._heard_stop = mock.Mock()
        a.overlay = mock.Mock()
        a.is_away = lambda: away
        return a

    def test_held_box_arms_and_goes_on_his_input(self):
        a = self.bare()
        self.assertFalse(a._input_should_arm())
        a.hold_until_input()
        self.assertTrue(a._input_should_arm())
        a._input_stop("key")
        a.overlay.hide.assert_called_once()
        a._heard_stop.assert_not_called()
        self.assertFalse(a._input_should_arm())

    def test_away_mode_ends_on_his_input(self):
        a = self.bare(away=True)
        self.assertTrue(a._input_should_arm())
        fake = types.ModuleType("jarvis.routines")
        fake.input_seen = mock.Mock()
        with mock.patch.dict(sys.modules, {"jarvis.routines": fake}):
            import jarvis
            with mock.patch.object(jarvis, "routines", fake, create=True):
                a._input_stop("click")
        fake.input_seen.assert_called_once()
        a._heard_stop.assert_not_called()


class PhoneAllowlistTest(unittest.TestCase):
    # The 2026-11-20 phone rules. Since 2026-11-22 (owner: "allow Telegram bot for full
    # access") they apply only with `[telegram_link] full_access = false`, so these tests
    # turn it off; full access is tested in tests/test_telegram_full.py.
    def setUp(self):
        p = mock.patch.object(apphooks.AppHooks, "_full_access", staticmethod(lambda: False))
        p.start()
        self.addCleanup(p.stop)

    def hooks(self, decided, result="Paused."):
        app = SimpleNamespace(_busy=threading.Lock())
        app._decide_words = mock.Mock(return_value=decided)
        app._run_decided = mock.Mock(return_value=result)
        return apphooks.AppHooks(app), app

    def test_media_and_questions_run(self):
        h, app = self.hooks(("media", {"action": "pause"}))
        self.assertEqual(h.run_command("pause the music", source="telegram"), "Paused.")
        app._run_decided.assert_called_once()
        self.assertEqual(app._run_decided.call_args.kwargs["pre_allowed"], False)
        self.assertFalse(app._busy.locked())

    def test_ordinary_commands_run_from_the_phone(self):
        # Design note: "it didn't even open Spotify from my phone".
        for decided in (("spotify_resume", {}), ("open_app", {"name": "Spotify"}),
                        ("youtube_play", {"query": "lofi"}), ("whatsapp_open", {}),
                        ("steps", {"steps": [["media", {}], ["open_app", {}]]})):
            h, app = self.hooks(decided, result="Done it.")
            app.tools = SimpleNamespace(screen_allowed=True)
            seen = []
            app._run_decided.side_effect = lambda *a, **k: seen.append(
                app.tools.screen_allowed) or "Done it."
            self.assertEqual(h.run_command("play spotify", source="telegram"), "Done it.")
            self.assertEqual(seen, [False])          # no on-screen fallback from the phone
            self.assertTrue(app.tools.screen_allowed)  # put back after

    def test_things_that_need_him_at_the_pc_are_refused(self):
        for decided in (("screen_task", {"goal": "send hi"}), ("labels", {"op": "click"}),
                        ("dictate", {}), ("jarvis_shutdown", {}), ("like", {}),
                        ("steps", {"steps": [["media", {}], ["screen_task", {}]]})):
            h, app = self.hooks(decided)
            self.assertEqual(h.run_command("do it", source="telegram"), apphooks.PHONE_NO)
            app._run_decided.assert_not_called()

    def test_hard_tier_words_refused_before_anything(self):
        h, app = self.hooks(("open_app", {"name": "x"}))
        out = h.run_command("delete my downloads folder", source="telegram")
        self.assertTrue(out.startswith("I can't do that."))
        app._run_decided.assert_not_called()

    def test_typed_allowed_never_counts_and_confirm_is_refused(self):
        h, app = self.hooks(("media", {"action": "pause"}))
        self.assertEqual(h.run_command("send hi to mom allowed allowed", "telegram"),
                         apphooks.PHONE_TIER)
        app._decide_words.assert_not_called()
        h, app = self.hooks(("timer", {}), result=Confirm("Like it?", lambda: "liked"))
        self.assertEqual(h.run_command("like this", "telegram"), apphooks.PHONE_TIER)

    def test_question_back_is_its_text(self):
        h, _ = self.hooks(("timer", {}), result=Question("Which timer?"))
        self.assertEqual(h.run_command("cancel the timer", "telegram"), "Which timer?")


if __name__ == "__main__":
    unittest.main()
