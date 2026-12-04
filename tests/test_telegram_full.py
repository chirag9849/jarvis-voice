"""Telegram full access (design note: "allow Telegram bot for full access", deleting
after "allowed, allowed"; 12:50: "Allow putting passwords and sending emails, not money").
Fakes only: no real windows, mouse, keys, Telegram network, tokens or data/ files; the
screen agent, Claude and the app are stand-ins."""
import json
import logging
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import agent, apphooks, control, credit, eyes, redact, tools, typer
from jarvis import telegram_link as tg
from jarvis.tools import Confirm, Question

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")
_TGFILE = mock.patch.object(tg, "FILE", Path(_TMP.name) / "telegram.json")


def setUpModule():
    _CREDIT.start()
    _TGFILE.start()


def tearDownModule():
    _TGFILE.stop()
    _CREDIT.stop()


# ---- the hooks (jarvis.apphooks) ------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class HooksBase(unittest.TestCase):
    def setUp(self):
        redact.clear()
        self.addCleanup(redact.clear)
        for p in (mock.patch.object(apphooks.AppHooks, "_full_access",
                                    staticmethod(lambda: True)),
                  mock.patch.object(apphooks.AppHooks, "_paired",
                                    staticmethod(lambda: 777)),
                  mock.patch.object(apphooks.AppHooks, "_front",
                                    staticmethod(lambda: (4242, "example.com")))):
            p.start()
            self.addCleanup(p.stop)

    def hooks(self, decided=("media", {"action": "pause"}), result="Done."):
        app = SimpleNamespace(_busy=threading.Lock(), cfg={"commands": {"mode": "model"}},
                              shutdown=mock.Mock())
        app.tools = SimpleNamespace(screen_allowed=False, delete_allowed=False, heard=None,
                                    remote=False, secrets_allowed=False, email_allowed=False)
        seen = []

        def run(name, args, text, source, pre_allowed=False):
            seen.append({"name": name, "args": args, "source": source,
                         "pre_allowed": pre_allowed,
                         "screen": app.tools.screen_allowed,
                         "delete": app.tools.delete_allowed, "heard": app.tools.heard,
                         "secrets": app.tools.secrets_allowed,
                         "email": app.tools.email_allowed, "remote": app.tools.remote})
            return result(name, args, text) if callable(result) else result
        app._decide_words = mock.Mock(return_value=decided)
        app._run_decided = mock.Mock(side_effect=run)
        h = apphooks.AppHooks(app)
        h._clock = Clock()
        return h, app, seen


class FullAccessTest(HooksBase):
    def test_everything_voice_runs_runs_from_telegram(self):
        for decided in (("screen_task", {"goal": "turn on dark mode"}),
                        ("labels", {"op": "click"}), ("like", {}), ("dictate", {}),
                        ("media", {"action": "pause"}),
                        ("steps", {"steps": [["media", {}], ["screen_task", {}]]})):
            h, app, seen = self.hooks(decided, result="Done it.")
            self.assertEqual(h.run_command("do it", source="telegram"), "Done it.", decided)
            self.assertEqual(len(seen), 1, decided)
            self.assertTrue(seen[0]["pre_allowed"], decided)     # easier tier: no asking
            self.assertTrue(seen[0]["screen"], decided)          # on-screen work allowed
            self.assertFalse(seen[0]["delete"], decided)         # deleting needs his OK
            self.assertEqual(seen[0]["source"], "telegram")
            # Put back after, and the lock free.
            self.assertFalse(app.tools.screen_allowed)
            self.assertIsNone(app.tools.heard)
            self.assertFalse(app._busy.locked())

    def test_heard_is_his_words_for_one_action(self):
        h, app, seen = self.hooks(("app_control", {"app": "spotify"}))
        h.run_command("hit play on spotify", "telegram")
        self.assertEqual(seen[0]["heard"], "hit play on spotify")
        h, app, seen = self.hooks(("steps", {"steps": []}))
        h.run_command("pause and mute", "telegram")
        self.assertIsNone(seen[0]["heard"])

    def test_an_easier_tier_confirm_is_resumed_at_once(self):
        # The app's real _run_decided: a Confirm (a chat message, then the agent asking
        # again) is resumed with no question, like "allowed allowed" said ahead by voice.
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        calls = []

        def second():
            calls.append("second")
            return "Sent."

        def first():
            calls.append("first")
            return Confirm("Press Enter in the chat?", second)
        plan = tools.Plan("On screen", lambda: Confirm('Send "hi" to Mom on WhatsApp?', first))
        a._plan_for = lambda name, args: plan
        h, app, _ = self.hooks(("screen_task", {"goal": "send hi to Mom", "message": "hi",
                                                "to": "Mom", "app": "whatsapp"}))
        app._run_decided = a._run_decided
        self.assertEqual(h.run_command("send hi to mom on whatsapp", "telegram"), "Sent.")
        self.assertEqual(calls, ["first", "second"])

    def test_too_many_confirms_stop_with_a_plain_line(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)

        def again():
            return Confirm("Close it?", again)
        a._plan_for = lambda name, args: tools.Plan("x", again)
        h, app, _ = self.hooks(("screen_task", {"goal": "close every tab"}))
        app._run_decided = a._run_decided
        out = h.run_command("close every tab", "telegram")
        self.assertIn("more OKs than one command gets", out)
        self.assertIn("Close it?", out)

    def test_question_back_is_its_text(self):
        h, _, _ = self.hooks(("timer", {}), result=Question("Which timer?"))
        self.assertEqual(h.run_command("cancel the timer", "telegram"), "Which timer?")

    def test_still_never_money_password_changes_security_posts_system(self):
        # 2026-11-22 12:50: entering a password and sending email are allowed now (tested
        # below); "type my password" and "reply to the email" left this list.
        for text in ("buy this on amazon", "pay Rohan 500 rupees", "send me the OTP",
                     "turn off the firewall", "change my password", "reset my password",
                     "show my saved passwords", "turn off two factor",
                     "type my card number 4111111111111111", "my cvv is 123",
                     "enter my UPI PIN 1234", "type the ATM pin 4321",
                     "post this on instagram", "open powershell", "delete my account",
                     "uninstall discord", "format the d drive", "block Rohan on whatsapp",
                     "buy this, allowed allowed"):
            h, app, seen = self.hooks()
            self.assertEqual(h.run_command(text, "telegram"), apphooks.PHONE_NEVER, text)
            app._decide_words.assert_not_called()
            self.assertEqual(seen, [], text)
            self.assertIsNone(h._pending_delete, text)

    def test_shutdown_runs_after_the_reply(self):
        h, app, seen = self.hooks()
        with mock.patch.object(apphooks.threading, "Timer") as timer:
            out = h.run_command("shut down jarvis", "telegram")
        self.assertIn("Turning off", out)
        timer.assert_called_once_with(apphooks.SHUTDOWN_DELAY_S, app.shutdown)
        timer.return_value.start.assert_called_once()
        app._decide_words.assert_not_called()
        self.assertEqual(seen, [])

    def test_off_switch_brings_the_old_rules_back(self):
        h, app, seen = self.hooks(("screen_task", {"goal": "x"}))
        with mock.patch.object(apphooks.AppHooks, "_full_access", staticmethod(lambda: False)):
            self.assertEqual(h.run_command("do it", "telegram"), apphooks.PHONE_NO)
            self.assertEqual(h.run_command("send hi allowed allowed", "telegram"),
                             apphooks.PHONE_TIER)
            h2, _, seen2 = self.hooks(("open_app", {"name": "x"}))
            out = h2.run_command("delete my screenshots folder", "telegram")
        self.assertTrue(out.startswith("I can't do that."))
        self.assertEqual(seen + seen2, [])


REFUSED = ("answer", {"text": agent.HARD_MSG})      # the brain's answer to a screen delete


class DeleteTest(HooksBase):
    # Since the review (2026-11-22) a delete is decided first: a fixed action runs as it
    # is, only a delete nothing handles (the brain refuses it / a screen task) is asked.
    def test_asks_once_then_his_allowed_allowed_runs_it(self):
        h, app, seen = self.hooks(REFUSED)
        out = h.run_command("delete the old screenshots folder", "telegram")
        self.assertEqual(out, "Delete the old screenshots folder? Reply \"allowed, allowed\" "
                              "within 2 minutes to go ahead.")
        self.assertEqual(seen, [])
        h._clock.t += 30
        self.assertEqual(h.run_command("Allowed, allowed!", "telegram"), "Done.")
        (run,) = seen
        self.assertEqual((run["name"], run["args"]),
                         ("screen_task", {"goal": "delete the old screenshots folder"}))
        self.assertTrue(run["delete"] and run["screen"] and run["pre_allowed"])
        self.assertFalse(app.tools.delete_allowed)                # only for that command
        # The OK is used up: another "allowed, allowed" does nothing.
        self.assertIn("Nothing is waiting", h.run_command("allowed allowed", "telegram"))
        self.assertEqual(len(seen), 1)

    def test_a_fixed_action_takes_a_delete_word_first(self):
        for decided in (("timer", {"op": "cancel", "minutes": 10}),
                        ("routine", {"op": "delete", "name": "study"})):
            h, app, seen = self.hooks(decided, result="Cancelled.")
            self.assertEqual(h.run_command("delete the 10 minute timer", "telegram"),
                             "Cancelled.")
            self.assertEqual([(r["name"], r["delete"]) for r in seen],
                             [(decided[0], False)])
            self.assertIsNone(h._pending_delete)

    def test_allowed_allowed_in_the_command_itself_is_the_ok(self):
        for text in ("delete the old screenshots folder, allowed allowed",
                     "allowed allowed delete the old screenshots folder"):
            h, app, seen = self.hooks(REFUSED)
            h.run_command(text, "telegram")
            self.assertEqual([(r["name"], r["args"]["goal"], r["delete"]) for r in seen],
                             [("screen_task", "delete the old screenshots folder", True)])

    def test_too_late_does_nothing(self):
        h, app, seen = self.hooks(REFUSED)
        h.run_command("delete the old screenshots folder", "telegram")
        h._clock.t += apphooks.DELETE_WAIT_S + 1
        self.assertEqual(h.run_command("allowed allowed", "telegram"), apphooks.DELETE_LATE)
        self.assertEqual(seen, [])

    def test_another_chat_paired_since_does_nothing(self):
        h, app, seen = self.hooks(REFUSED)
        h.run_command("delete the old screenshots folder", "telegram")
        with mock.patch.object(apphooks.AppHooks, "_paired", staticmethod(lambda: 555)):
            self.assertEqual(h.run_command("allowed allowed", "telegram"),
                             apphooks.DELETE_LATE)
        self.assertEqual(seen, [])

    def test_another_window_in_front_since_does_nothing(self):
        h, app, seen = self.hooks(REFUSED)
        h.run_command("delete the old screenshots folder", "telegram")
        self.assertEqual(h._pending_delete["front"], (4242, "example.com"))
        with mock.patch.object(apphooks.AppHooks, "_front",
                               staticmethod(lambda: (99, "example.com"))):
            self.assertEqual(h.run_command("allowed allowed", "telegram"),
                             apphooks.DELETE_MOVED)
        self.assertEqual(seen, [])

    def test_anything_else_cancels_and_runs_as_a_new_command(self):
        h, app, seen = self.hooks(result="Paused.")
        app._decide_words.side_effect = [REFUSED, ("media", {"action": "pause"})]
        h.run_command("delete the old screenshots folder", "telegram")
        out = h.run_command("pause the music", "telegram")
        self.assertEqual(out, apphooks.DELETE_NO + "\nPaused.")
        self.assertEqual([r["name"] for r in seen], ["media"])
        self.assertFalse(seen[0]["delete"])
        self.assertIsNone(h._pending_delete)

    def test_a_single_allowed_cancels(self):
        h, app, seen = self.hooks(REFUSED)
        h.run_command("delete the old screenshots folder", "telegram")
        self.assertEqual(h.run_command("allowed", "telegram"), apphooks.DELETE_NO)
        self.assertEqual(seen, [])
        self.assertIn("Nothing is waiting", h.run_command("allowed allowed", "telegram"))


class PowerTest(HooksBase):
    """The PC itself from Telegram (design note: "Yes, after allowed allowed")."""
    def setUp(self):
        super().setUp()
        p = mock.patch.object(apphooks, "_power_cmd", return_value=True)
        self.cmd = p.start()
        self.addCleanup(p.stop)

    def test_phrases(self):
        for t, want in (("shut down the computer", "shutdown"), ("Shutdown my PC.", "shutdown"),
                        ("turn the pc off", "shutdown"), ("restart my laptop", "restart"),
                        ("reboot the pc", "restart"), ("cancel the shutdown", "cancel"),
                        ("how do I restart my pc", None), ("shut down", None),
                        ("shut down jarvis", None)):
            self.assertEqual(apphooks.pc_power(t), want, t)

    def test_asks_then_his_allowed_allowed_shuts_down(self):
        h, app, seen = self.hooks()
        out = h.run_command("shut down the computer", "telegram")
        self.assertEqual(out, "Shut down the PC? Reply \"allowed, allowed\" within 2 minutes "
                              "to go ahead.")
        self.cmd.assert_not_called()
        h._clock.t += 30
        out = h.run_command("allowed, allowed", "telegram")
        self.assertIn("Shutting down the PC in 20 seconds", out)
        self.cmd.assert_called_once_with("shutdown")
        self.assertEqual(seen, [])
        app._decide_words.assert_not_called()
        self.assertIn("Nothing is waiting", h.run_command("allowed allowed", "telegram"))
        self.assertEqual(self.cmd.call_count, 1)

    def test_allowed_allowed_in_the_command_runs_at_once(self):
        for text in ("allowed allowed restart my pc", "restart my pc, allowed allowed"):
            self.cmd.reset_mock()
            h, app, seen = self.hooks()
            self.assertIn("Restarting the PC", h.run_command(text, "telegram"))
            self.cmd.assert_called_once_with("restart")

    def test_late_or_other_chat_does_nothing(self):
        h, _, _ = self.hooks()
        h.run_command("shut down the pc", "telegram")
        h._clock.t += apphooks.DELETE_WAIT_S + 1
        self.assertIn("Too late", h.run_command("allowed allowed", "telegram"))
        h.run_command("shut down the pc", "telegram")
        with mock.patch.object(apphooks.AppHooks, "_paired", staticmethod(lambda: 555)):
            self.assertIn("Too late", h.run_command("allowed allowed", "telegram"))
        self.cmd.assert_not_called()

    def test_anything_else_cancels_it(self):
        h, app, seen = self.hooks(result="Paused.")
        h.run_command("shut down the pc", "telegram")
        out = h.run_command("pause the music", "telegram")
        self.assertEqual(out, "Not confirmed, so I didn't shut down the PC.\nPaused.")
        h.run_command("shut down the pc", "telegram")
        self.assertEqual(h.run_command("allowed", "telegram"),
                         "Not confirmed, so I didn't shut down the PC.")
        self.cmd.assert_not_called()

    def test_cancel_needs_no_ok(self):
        h, _, _ = self.hooks()
        self.assertIn("Cancelled", h.run_command("cancel shutdown", "telegram"))
        self.cmd.assert_called_once_with("cancel")
        self.cmd.return_value = False
        self.assertIn("No shutdown", h.run_command("cancel the shutdown", "telegram"))

    def test_voice_still_refuses_the_pc(self):
        from jarvis import commands
        got = commands.match("shut down the computer", "model")
        self.assertEqual(got[0], "answer")
        self.assertIn("can't turn off the computer", got[1]["text"])


class VoiceNoteOkTest(HooksBase):
    """A Telegram voice note (heard=True) is heard, not typed: its "allowed, allowed" is
    never the OK for the PC's power, a delete or a waiting question (rule 81; safety
    apply 2026-12-04). The note may still ask; the typed OK then runs it."""
    def setUp(self):
        super().setUp()
        p = mock.patch.object(apphooks, "_power_cmd", return_value=True)
        self.cmd = p.start()
        self.addCleanup(p.stop)

    def test_ok_in_the_note_asks_instead_of_powering(self):
        for text, what in (("restart my pc, allowed allowed", "Restart"),
                           ("allowed allowed restart my pc", "Restart"),
                           ("Allowed, allowed. Shut down the computer.", "Shut down"),
                           ("allowed allowed restart my pc allowed allowed", "Restart")):
            self.cmd.reset_mock()
            h, app, seen = self.hooks()
            out = h.run_command(text, "telegram", heard=True)
            self.cmd.assert_not_called()
            self.assertTrue(out.startswith(apphooks.VOICE_OK), out)
            self.assertIn(f"{what} the PC? Reply", out)
            self.assertEqual(h._pending_delete["kind"], "power")
            self.assertEqual(seen, [])

    def test_typed_ok_after_a_voice_request_runs_it(self):
        h, app, seen = self.hooks()
        h.run_command("restart my pc, allowed allowed", "telegram", heard=True)
        h._clock.t += 30
        self.assertIn("Restarting the PC", h.run_command("allowed, allowed", "telegram"))
        self.cmd.assert_called_once_with("restart")

    def test_typed_ok_still_works_as_before(self):
        h, app, seen = self.hooks()
        self.assertIn("Restarting the PC",
                      h.run_command("restart my pc, allowed allowed", "telegram"))
        self.cmd.assert_called_once_with("restart")

    def test_spoken_ok_to_a_waiting_power_question_doesnt_count(self):
        h, app, seen = self.hooks()
        h.run_command("shut down the computer", "telegram")
        h._clock.t += 10
        for said in ("allowed, allowed", "Allowed. Allowed."):
            self.assertEqual(h.run_command(said, "telegram", heard=True), apphooks.VOICE_OK)
        self.cmd.assert_not_called()
        self.assertEqual(h._pending_delete["kind"], "power")
        # The question still waits for his typed OK.
        self.assertIn("Shutting down", h.run_command("allowed allowed", "telegram"))
        self.cmd.assert_called_once_with("shutdown")

    def test_spoken_ok_with_words_while_a_question_waits_runs_nothing(self):
        h, app, seen = self.hooks()
        h.run_command("shut down the computer", "telegram")
        out = h.run_command("yes do it, allowed allowed", "telegram", heard=True)
        self.assertTrue(out.startswith(apphooks.VOICE_OK), out)
        self.cmd.assert_not_called()
        self.assertEqual(seen, [])
        app._decide_words.assert_not_called()
        self.assertEqual(h._pending_delete["kind"], "power")

    def test_ok_in_the_note_asks_before_a_delete(self):
        h, app, seen = self.hooks(REFUSED)
        out = h.run_command("delete the old screenshots folder, allowed allowed",
                            "telegram", heard=True)
        self.assertTrue(out.startswith(apphooks.VOICE_OK), out)
        self.assertIn("Delete the old screenshots folder? Reply", out)
        self.assertTrue(all(not s["delete"] for s in seen))
        self.assertFalse(app.tools.delete_allowed)
        self.assertIsNotNone(h._pending_delete)

    def test_spoken_ok_to_a_waiting_delete_doesnt_count(self):
        h, app, seen = self.hooks(REFUSED)
        h.run_command("delete the old screenshots folder", "telegram")
        n = len(seen)
        self.assertEqual(h.run_command("allowed allowed", "telegram", heard=True),
                         apphooks.VOICE_OK)
        self.assertEqual(len(seen), n)
        self.assertIsNotNone(h._pending_delete)
        # His typed OK still answers it.
        self.assertEqual(h.run_command("allowed allowed", "telegram"), "Done.")
        self.assertTrue(seen[-1]["delete"])

    def test_other_voice_notes_run_as_before(self):
        h, app, seen = self.hooks(("media", {"action": "pause"}), result="Paused.")
        self.assertEqual(h.run_command("pause the music", "telegram", heard=True), "Paused.")
        self.assertTrue(seen[0]["pre_allowed"])          # full access: easier tier, as typed
        self.assertIn("Cancelled", h.run_command("cancel shutdown", "telegram", heard=True))
        self.cmd.assert_called_once_with("cancel")
        # A voice note asking for power with no OK asks, as typed words do.
        self.assertTrue(h.run_command("restart my pc", "telegram", heard=True)
                        .startswith("Restart the PC? Reply"))
        h, app, seen = self.hooks(("app", {"name": "spotify"}), result="Opened.")
        # An OK said with an ordinary command changes nothing for it.
        self.assertEqual(h.run_command("open spotify allowed allowed", "telegram",
                                       heard=True), "Opened.")
        self.assertEqual(len(seen), 1)

    def test_limited_mode_refuses_the_spoken_ok_too(self):
        # `[telegram_link] full_access = false`: any "allowed, allowed" is refused.
        with mock.patch.object(apphooks.AppHooks, "_full_access", staticmethod(lambda: False)):
            h, app, seen = self.hooks(result="Paused.")
            self.assertEqual(h.run_command("restart my pc allowed allowed", "telegram",
                                           heard=True), apphooks.PHONE_TIER)
        self.assertEqual(seen, [])
        self.cmd.assert_not_called()

    def test_without_spoken_ok(self):
        w = apphooks.AppHooks._without_spoken_ok
        self.assertEqual(w("restart my pc, allowed allowed"), ("restart my pc", True))
        self.assertEqual(w("allowed allowed"), ("", True))
        self.assertEqual(w("pause the music"), ("pause the music", False))
        words, said = w("allowed allowed restart my pc allowed allowed")
        self.assertTrue(said)
        self.assertIsNone(agent.allowed_ahead(words))
        self.assertFalse(agent.confirms(words))


class LimitedModeLogTest(HooksBase):
    """`[telegram_link] full_access = false`: the words are logged only when they can't
    hold a password (the full-access path already did this)."""
    def setUp(self):
        super().setUp()
        p = mock.patch.object(apphooks.AppHooks, "_full_access", staticmethod(lambda: False))
        p.start()
        self.addCleanup(p.stop)

    def logged(self, h, text):
        with self.assertLogs("jarvis", logging.INFO) as cm:
            h.run_command(text, "telegram")
        return "\n".join(cm.output)

    def test_a_password_never_reaches_the_log(self):
        h, app, seen = self.hooks(decided=("type_text", {"text": "Hunter2!x"}))
        out = self.logged(h, "type my password Hunter2!x in the box")
        self.assertNotIn("Hunter2!x", out)
        self.assertIn("words not logged", out)
        h, app, seen = self.hooks(decided=("answer", {"text": "No."}))
        out = self.logged(h, "my wifi password is Tr0ub4dor&3")
        self.assertNotIn("Tr0ub4dor", out)

    def test_ordinary_words_are_still_logged(self):
        h, app, seen = self.hooks(result="Paused.")
        self.assertIn("'pause the music' -> media", self.logged(h, "pause the music"))
        self.assertFalse(app._busy.locked())


# ---- telegram_link: the filter and the switch -------------------------------------------------

class LinkTest(unittest.TestCase):
    def setUp(self):
        self.hooks = SimpleNamespace(commands=[])
        self.hooks.run_command = lambda text, source: (
            self.hooks.commands.append((text, source)) or "ok")
        tg._save({"chat_id": 777})
        self.addCleanup(lambda: tg._save({}))
        self.addCleanup(self.drain)

    def drain(self):
        while not tg._outbox.empty():
            tg._outbox.get_nowait()

    def enable(self, cfg):
        tg.enable(cfg, token=lambda: "", clock=lambda: 1000.0, now=lambda: 1_800_000_000.0)
        tg._st["hooks"] = self.hooks

    def msg(self, text):
        return {"update_id": 1, "message": {"chat": {"id": 777, "type": "private"},
                                            "text": text, "date": 1_800_000_000}}

    def test_full_access_passes_allowed_allowed_to_the_hooks(self):
        self.enable({"full_access": True})
        self.assertTrue(tg.full_access())
        tg.handle(self.msg("allowed, allowed"))
        tg.handle(self.msg("delete the old folder allowed allowed"))
        self.assertEqual([t for t, _ in self.hooks.commands],
                         ["allowed, allowed", "delete the old folder allowed allowed"])

    def test_switch_off_drops_it_like_before(self):
        for off in (False, "false", "off"):
            self.hooks.commands.clear()
            self.enable({"full_access": off})
            self.assertFalse(tg.full_access(), off)
            tg.handle(self.msg("allowed, allowed"))
            self.assertEqual(self.hooks.commands, [], off)

    def test_hooks_read_the_switch(self):
        self.enable({"full_access": False})
        self.assertFalse(apphooks.AppHooks._full_access())
        self.enable({"full_access": True})
        self.assertTrue(apphooks.AppHooks._full_access())

    def test_no_section_uses_the_default(self):
        # No [telegram_link] full_access: the author's install keeps full access (his
        # config.toml has no such section); the public copy's default is off, so a
        # hand-written config.toml never opens the phone up (hunt 2026-12-03).
        self.enable({})
        public = not (Path(__file__).resolve().parent.parent / ".publicreplace").exists()
        self.assertIs(tg.DEFAULTS["full_access"], not public)
        self.assertEqual(tg.full_access(), not public)


# ---- tools: the screen task with deleting OK'd ------------------------------------------------

class FakeTask:
    made: list = []

    def __init__(self, goal, window=None, progress=None, cancel=None, **kw):
        self.goal, self.window = goal, window
        self.grants = agent._grants(kw.get("grants"))
        FakeTask.made.append(self)

    def run(self):
        return agent.TaskResult(True, "Deleted.", 0.002, 3, [])


class NoWait:
    def is_set(self):
        return False

    def wait(self, t=None):
        return False


class ToolsDeleteTest(unittest.TestCase):
    def setUp(self):
        FakeTask.made = []
        for p in (mock.patch.object(agent, "ScreenTask", FakeTask),
                  mock.patch.object(eyes, "_eyes", mock.Mock()),
                  mock.patch.object(control, "target_window", return_value=77),
                  mock.patch.object(tools.Tools, "_front_now", return_value=(0, ""))):
            p.start()
            self.addCleanup(p.stop)
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"agent": {}, "general": {"browser": "x"}, "whatsapp": {"web": True}}
        t.memory = mock.Mock()
        t.memory.contact.return_value = None
        t.cancel = NoWait()
        t.heard = None
        t.screen_allowed = True
        self.t = t

    def test_voice_and_unconfirmed_deletes_stay_refused(self):
        self.assertFalse(tools.Tools.delete_allowed)
        out = self.t.plan("screen_task", {"goal": "delete the old screenshots folder"}).run()
        self.assertEqual(out, agent.HARD_MSG)
        self.assertEqual(self.t._run_screen("delete the old screenshots folder"),
                         agent.HARD_MSG)
        self.assertEqual(FakeTask.made, [])

    def test_ok_d_delete_runs_with_a_delete_grant(self):
        self.t.delete_allowed = True
        out = self.t.plan("screen_task", {"goal": "delete the old screenshots folder"}).run()
        self.assertEqual(out, "Deleted.")
        (task,) = FakeTask.made
        self.assertEqual([g.kind for g in task.grants], ["delete"])

    def test_ok_d_delete_never_covers_other_hard_parts(self):
        self.t.delete_allowed = True
        for goal in ("delete my account", "delete this and buy the new one",
                     "uninstall discord", "send an email then delete it"):
            out = self.t.plan("screen_task", {"goal": goal}).run()
            self.assertEqual(out, agent.HARD_MSG, goal)
        self.assertEqual(FakeTask.made, [])


class SettingsRouteTest(ToolsDeleteTest):
    """"Open extend monitor settings" goes to Windows Settings, not the window in front."""
    def test_settings_page(self):
        for goal, want in (("Open extend monitor settings", "display"),
                           ("turn on bluetooth in settings", "bluetooth"),
                           ("open sound settings", "sound"), ("open settings", ""),
                           ("open youtube settings", None), ("open brave settings", None),
                           ("extend my monitors", None)):
            self.assertEqual(tools.settings_page(goal), want, goal)

    def test_goes_to_settings_on_that_page(self):
        opened = []
        with mock.patch.object(tools.Tools, "_open_settings", staticmethod(opened.append)), \
                mock.patch.object(control, "find_window", return_value=55):
            out = self.t.plan("screen_task", {"goal": "Open extend monitor settings"}).run()
            if isinstance(out, Confirm):
                out = out.resume()
        self.assertEqual(out, "Deleted.")             # FakeTask's own line
        self.assertEqual(opened, ["display"])
        (task,) = FakeTask.made
        self.assertEqual(task.window, 55)

    def test_a_named_app_is_kept(self):
        with mock.patch.object(tools.Tools, "_open_settings") as o:
            self.t.plan("screen_task", {"goal": "open settings", "app": "youtube"}).run()
        o.assert_not_called()


# ---- the agent: deleting controls with a delete grant -----------------------------------------

HWND = 4242
H = agent.HAIKU


def block(kind, **kw):
    b = SimpleNamespace(type=kind, **kw)
    b.model_dump = lambda exclude_none=True: {k: v for k, v in vars(b).items()
                                              if k != "model_dump"}
    return b


def text(t):
    return block("text", text=t)


def click(x, y, i=1):
    return block("tool_use", id=f"t{i}", name="left_click", toolset_name="computer",
                 input={"coordinate": [x, y]})


def key(k, i=1):
    return block("tool_use", id=f"t{i}", name="key", toolset_name="computer",
                 input={"text": k})


class FakeClient:
    def __init__(self, turns):
        self.turns = list(turns)
        self.sent = []
        self.messages = self

    def create(self, **req):
        self.sent.append(dict(req, messages=list(req["messages"])))
        turn = self.turns.pop(0) if self.turns else [text("CANT: (script ran out)")]
        stop = "tool_use" if any(b.type == "tool_use" for b in turn) else "end_turn"
        return SimpleNamespace(content=turn, stop_reason=stop, usage=SimpleNamespace(
            input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
            cache_creation_input_tokens=0))


class FakeDesktop:
    def __init__(self, exe="brave.exe", title="Watch history - YouTube - Brave",
                 url="www.youtube.com/feed/history"):
        self.fg, self.exe_name, self.title_text, self.url_text = HWND, exe, title, url
        self.r = (100, 50, 1060, 590)
        self.focus = None
        self.labels = {}
        self.clicks, self.presses, self.typed = [], [], []
        self.shade = 0
        self.section = None

    def foreground(self):
        return self.fg

    def same_window(self, fg, hwnd):
        return bool(fg) and fg == hwnd

    def is_shell(self, hwnd):
        return False

    def rect(self, hwnd):
        return self.r

    def capture(self, rect):
        left, top, right, bottom = rect
        return np.full((bottom - top, right - left, 3), self.shade, np.uint8)

    def title(self, hwnd):
        return self.title_text

    def exe(self, hwnd):
        return self.exe_name

    def url(self, hwnd):
        return self.url_text

    def focused(self):
        return self.focus

    def labels_at(self, x, y):
        return self.labels.get((x, y), [])

    def settings_section(self, hwnd):
        return self.section

    def _acted(self):
        self.shade = (self.shade + 37) % 256

    def click(self, x, y, count=1):
        self.clicks.append((x, y, count))
        self._acted()

    def move(self, x, y):
        pass

    def scroll(self, direction, amount):
        self._acted()

    def press(self, mods, k):
        self.presses.append("+".join(list(mods) + [k]))
        self._acted()

    def type_text(self, t):
        self.typed.append(t)
        self._acted()

    def cursor(self):
        return (5, 5)

    def set_cursor(self, x, y):
        pass

    def find(self, name):
        return None

    def bring_up(self, hwnd):
        self.fg = hwnd
        return True


class AgentDeleteTest(unittest.TestCase):
    def run_task(self, turns, d, grants=None, goal="delete this from my watch history"):
        client = FakeClient(turns)
        task = agent.ScreenTask(goal, None, lambda s, t=None: None, None, client=client,
                                cfg={"settle_s": 0, "sonnet_retry": False}, desktop=d,
                                sleep=lambda s: None, grants=grants)
        return task.run(), client

    def error(self, client, n):
        return client.sent[n]["messages"][-1]["content"][0]

    def test_deleting_controls_need_the_grant(self):
        for label in ("Delete", "Remove from watch history", "Move to trash"):
            d = FakeDesktop()
            d.labels[(400, 250)] = [("ButtonControl", label)]
            res, client = self.run_task([[click(300, 200)], [text("CANT: no")]], d)
            self.assertEqual(d.clicks, [], label)
            self.assertTrue(self.error(client, 1).get("is_error"), label)
            d = FakeDesktop()
            d.labels[(400, 250)] = [("ButtonControl", label)]
            res, client = self.run_task([[click(300, 200)], [text("DONE: removed")]], d,
                                        grants=[{"kind": "delete"}])
            self.assertTrue(res.done, (label, res))
            self.assertEqual(len(d.clicks), 1, label)

    def test_the_grant_covers_the_whole_task_and_its_confirm(self):
        d = FakeDesktop()
        d.labels[(400, 250)] = [("ButtonControl", "Delete")]
        d.labels[(500, 300)] = [("ButtonControl", "Confirm delete")]
        res, client = self.run_task([[click(300, 200)], [click(400, 250, 2)],
                                     [text("DONE: deleted")]], d,
                                    grants=[{"kind": "delete"}])
        self.assertTrue(res.done, res)
        self.assertEqual(len(d.clicks), 2)

    def test_the_grant_never_covers_other_hard_controls_or_keys(self):
        for label in ("Delete account", "Buy now", "Share", "Remove payment method",
                      "Delete and post", "Uninstall"):
            d = FakeDesktop()
            d.labels[(400, 250)] = [("ButtonControl", label)]
            res, client = self.run_task([[click(300, 200)], [text("CANT: no")]], d,
                                        grants=[{"kind": "delete"}])
            self.assertEqual(d.clicks, [], label)
        d = FakeDesktop()
        res, client = self.run_task([[key("Delete")], [text("CANT: no")]], d,
                                    grants=[{"kind": "delete"}])
        self.assertEqual(d.presses, [])
        self.assertTrue(self.error(client, 1).get("is_error"))

    def test_claude_is_told_deleting_is_ok_d(self):
        d = FakeDesktop()
        res, client = self.run_task([[text("DONE: ok")]], d, grants=[{"kind": "delete"}])
        self.assertIn("OK'd deleting", str(client.sent[0]["messages"]))
        res, client = self.run_task([[text("DONE: ok")]], FakeDesktop())
        self.assertNotIn("OK'd deleting", str(client.sent[0]["messages"]))


class RulesTest(unittest.TestCase):
    def test_hard_kinds_and_delete_only(self):
        self.assertEqual(agent.hard_kinds("delete my account"), ["delete", "security"])
        self.assertEqual(agent.hard_kinds("hello there"), [])
        for t in ("delete the old screenshots folder", "remove this song from my playlist",
                  "clear my browsing history", "trash the draft notes file"):
            self.assertTrue(agent.delete_only(t), t)
        for t in ("delete my account", "buy this", "uninstall discord",
                  "format the d drive", "delete this then post it", "play music"):
            self.assertFalse(agent.delete_only(t), t)

    def test_hard_request_is_unchanged(self):
        for t, want in (("delete my account", "delete"), ("buy this", "money"),
                        ("send an email to my boss", None), ("yeah send it now", None),
                        ("play music", None)):
            self.assertEqual(agent.hard_request(t), want, t)
        self.assertEqual(agent.hard_request("send an email to my boss", screen=True), "email")
        self.assertEqual(agent.hard_request("yeah send it now", screen=True), "email")
        self.assertIsNone(agent.hard_request("send it on whatsapp", screen=True))

    def test_remote_refusal_and_secret_entry(self):
        for t in ("type my password Hunter2", "log in to Netflix with password Hunter2",
                  "enter the OTP 482913", "reply to the email from Rohan saying ok",
                  "forward this email to Rohan", "delete the old screenshots folder",
                  "play music"):
            self.assertIsNone(agent.remote_refusal(t), t)
        for t, kind in (("change my password", "security"),
                        ("reset my password to Hunter3", "security"),
                        ("show my saved passwords", "security"),
                        ("turn off two factor", "security"),
                        ("type my card number 4111", "money"), ("my cvv is 123", "money"),
                        ("enter my UPI PIN 1234", "money"), ("buy this", "money"),
                        ("post this on instagram", "public"), ("open powershell", "system"),
                        ("delete my account", "security"), ("uninstall discord", "delete")):
            self.assertEqual(agent.remote_refusal(t), kind, t)
        self.assertTrue(agent.secret_entry("log in with password Hunter2"))
        self.assertFalse(agent.secret_entry("change my password"))
        self.assertFalse(agent.secret_entry("play music"))

    def test_secret_boxes_and_signin_pages(self):
        box = {"type": "EditControl", "name": "Password", "password": True}
        self.assertTrue(agent.secret_box_ok(box))
        self.assertTrue(agent.secret_box_ok({"type": "EditControl", "name": "Enter code"
                                             " (one-time code)"}))
        for name in ("Card number", "CVV", "UPI PIN", "PIN", "Account number",
                     "New password", "Confirm password", "Current password",
                     "Security code"):
            self.assertFalse(agent.secret_box_ok(dict(box, name=name)), name)
        self.assertTrue(agent.signin_secret_page(
            "https://accounts.google.com/v3/signin/challenge/pwd"))
        for url in ("myaccount.google.com/security", "amazon.in/gp/buy/spc/handlers/display",
                    "www.example.com/account/password", "www.paypal.com/signin/challenge",
                    "www.youtube.com/watch?v=1", ""):
            self.assertFalse(agent.signin_secret_page(url), url)


# ---- 12:50: passwords and email from Telegram, never money; secrets never shown -----------

class RedactTest(unittest.TestCase):
    def setUp(self):
        redact.clear()
        self.addCleanup(redact.clear)

    def test_held_words_are_masked_in_logs_text_and_rows(self):
        redact.hold("Hunter2!")
        with self.assertLogs("jarvis.anything", level="INFO") as cm:
            logging.getLogger("jarvis.anything").info("typed %r into %s", "Hunter2!", "it")
        self.assertNotIn("Hunter2!", cm.output[0])
        self.assertIn(redact.DOTS, cm.output[0])
        self.assertEqual(redact.mask("pw Hunter2! ok"), f"pw {redact.DOTS} ok")
        row = redact.scrub({"heard": "type Hunter2!", "args": {"text": "Hunter2!"},
                            "n": 3, "list": ["Hunter2!"]})
        self.assertNotIn("Hunter2!", json.dumps(row))
        self.assertEqual(row["n"], 3)

    def test_temporary_holds_end_and_short_words_are_ignored(self):
        redact.hold("hello there", keep=False)
        self.assertEqual(redact.mask("hello there"), redact.DOTS)
        redact.release("hello there")
        self.assertEqual(redact.mask("hello there"), "hello there")
        redact.hold("ab")
        self.assertEqual(redact.mask("ab cd"), "ab cd")

    def test_command_log_row_is_scrubbed(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        path = Path(_TMP.name) / "command_log.jsonl"
        a.cfg = {"commands": {"log": str(path)}}
        redact.hold("Hunter2!")
        a._log_command({"text": "type my password Hunter2!",
                        "args": {"text": "Hunter2!"}})
        body = path.read_text(encoding="utf-8")
        self.assertNotIn("Hunter2!", body)
        self.assertIn(redact.DOTS, body)

    def test_telegram_reply_is_masked(self):
        hooks = SimpleNamespace(run_command=lambda text, source: "Typed Hunter2! for you")
        tg.enable({}, token=lambda: "", clock=lambda: 1000.0, now=lambda: 1_800_000_000.0)
        tg._st["hooks"] = hooks
        tg._save({"chat_id": 777})
        self.addCleanup(lambda: tg._save({}))
        redact.hold("Hunter2!")
        tg.handle({"update_id": 1, "message": {"chat": {"id": 777, "type": "private"},
                                               "text": "type Hunter2!",
                                               "date": 1_800_000_000}})
        sent = []
        while not tg._outbox.empty():
            sent.append(tg._outbox.get_nowait())
        self.assertEqual(sent, [(777, f"Typed {redact.DOTS} for you")])


class HooksSecretEmailTest(HooksBase):
    def test_password_command_runs_with_secrets_and_never_shows_them(self):
        h, app, seen = self.hooks(
            ("type_text", {"text": "my password Hunter2!", "enter": False, "where": ""}),
            result=lambda name, args, text: f"Typed {args['text']} for you.")
        with self.assertLogs("jarvis", level="INFO") as cm:
            out = h.run_command("type my password Hunter2!", "telegram")
        self.assertNotIn("Hunter2!", out)
        self.assertIn(redact.DOTS, out)
        self.assertTrue(seen[0]["secrets"] and seen[0]["email"] and seen[0]["remote"])
        self.assertFalse(seen[0]["delete"])
        self.assertFalse(app.tools.secrets_allowed)                 # put back after
        logged = "\n".join(cm.output)
        self.assertIn("telegram command -> type_text (words not logged)", logged)
        self.assertNotIn("Hunter2!", logged)
        # Held for good: a later log line can't show it either.
        self.assertEqual(redact.mask("Hunter2!"), redact.DOTS)

    def test_plain_typing_is_held_only_for_the_command(self):
        h, app, seen = self.hooks(("type_text", {"text": "lofi beats", "enter": False,
                                                 "where": ""}),
                                  result="Typed it.")
        with self.assertLogs("jarvis", level="INFO") as cm:
            h.run_command("type lofi beats", "telegram")
        self.assertNotIn("lofi beats", "\n".join(cm.output))
        self.assertEqual(redact.mask("lofi beats"), "lofi beats")    # released after

    def test_email_reply_and_forward_go_to_the_screen_agent_with_email_ok(self):
        with mock.patch.object(apphooks.AppHooks, "_mail_app", lambda self: "gmail"):
            for text in ("reply to the email from Rohan saying I'll be there",
                         "forward this email to Rohan"):
                h, app, seen = self.hooks()
                self.assertEqual(h.run_command(text, "telegram"), "Done.")
                app._decide_words.assert_not_called()
                (run,) = seen
                self.assertEqual((run["name"], run["args"]),
                                 ("screen_task", {"goal": text, "app": "gmail"}))
                self.assertTrue(run["email"])

    def test_brain_refusals_of_allowed_things_become_screen_tasks(self):
        h, app, seen = self.hooks(("answer", {"text": agent.NO_SEND_MSG}))
        h.run_command("send it", "telegram")
        self.assertEqual((seen[0]["name"], seen[0]["args"]),
                         ("screen_task", {"goal": tools.Tools.SEND_DRAFT_GOAL}))
        text = "log in to Netflix with password Hunter2!"
        h, app, seen = self.hooks(("answer", {"text": agent.HARD_MSG}))
        out = h.run_command(text, "telegram")
        self.assertEqual((seen[0]["name"], seen[0]["args"]), ("screen_task", {"goal": text}))
        self.assertNotIn("Hunter2!", out)
        # A refusal of what stays refused stays an answer.
        h, app, seen = self.hooks(("answer", {"text": agent.HARD_MSG}))
        h.run_command("what's the weather", "telegram")
        self.assertEqual(seen[0]["name"], "answer")


class TyperTelegramTest(unittest.TestCase):
    """typer from Telegram (tools.secrets_allowed) and by voice (unchanged)."""

    def setUp(self):
        redact.clear()
        self.addCleanup(redact.clear)
        self.addCleanup(typer.disable)

    def on(self, focus, secrets=True, url="", exe="someapp.exe", title="Sign in"):
        w = MiniWorld(focus, exe=exe, title=title, url=url)
        t = SimpleNamespace(screen_allowed=True)
        if secrets:
            t.secrets_allowed = True
        typer.enable({"focus_wait_s": 0.0, "check_s": 0.0, "settle_s": 0.0},
                     hooks=SimpleNamespace(cancelled=lambda: False), tools=t, world=w)
        return w

    def run_plan(self, text, enter=False):
        return typer.plan("type_text", {"text": text, "enter": enter}).run()

    def test_password_box_from_telegram(self):
        w = self.on(pw_box())
        with self.assertLogs("jarvis", level="INFO") as cm:
            out = self.run_plan("Hunter2!", enter=True)
        self.assertEqual(out, "Typed your password and pressed Enter.")
        self.assertEqual(w.typed, ["Hunter2!"])                  # exactly, not trimmed
        self.assertNotIn("Hunter2!", "\n".join(cm.output))
        self.assertEqual(redact.mask("Hunter2!"), redact.DOTS)

    def test_letters_only_password_is_typed_into_a_password_box_only(self):
        # Design note: "type my password X" with X all letters, exactly as typed.
        w = self.on(pw_box())
        typer._tools.heard = "type my password SunShine"
        with self.assertLogs("jarvis", level="INFO") as cm:
            out = self.run_plan("my password SunShine")
        self.assertEqual(out, typer.TYPED_SECRET)
        self.assertEqual(w.typed, ["SunShine"])
        self.assertNotIn("SunShine", "\n".join(cm.output))
        self.assertEqual(redact.mask("SunShine"), redact.DOTS)
        w = self.on(box("Search"))
        typer._tools.heard = "type my password SunShine"
        self.assertEqual(self.run_plan("my password SunShine"), typer.NOT_PW_BOX)
        self.assertEqual(w.typed, [])

    def test_my_password_is_x_types_x_only_into_a_password_box(self):
        w = self.on(pw_box())
        self.assertEqual(self.run_plan("my password is Hunter2!"), typer.TYPED_SECRET)
        self.assertEqual(w.typed, ["Hunter2!"])
        w = self.on(box("Search"))
        self.assertEqual(self.run_plan("my password Hunter2!"), typer.NOT_PW_BOX)
        self.assertEqual(w.typed, [])

    def test_the_box_label_shows_dots(self):
        self.on(pw_box())
        label = typer.plan("type_text", {"text": "Hunter2!"}).label
        self.assertEqual(label, f"Type  ·  {redact.DOTS}")
        self.on(pw_box(), secrets=False)
        self.assertEqual(typer.plan("type_text", {"text": "hello"}).label, "Type  ·  hello")

    def test_voice_is_unchanged(self):
        w = self.on(pw_box(), secrets=False)
        self.assertEqual(self.run_plan("Hunter2!"), typer.SECRET_BOX)
        self.assertEqual(self.run_plan("my password Hunter2!"), typer.SECRET_WORDS_MSG)
        self.assertEqual(w.typed, [])

    def test_money_and_password_change_boxes_stay_refused(self):
        for name, password in (("Card number", False), ("CVV", False), ("UPI PIN", True),
                               ("New password", True), ("Confirm password", True)):
            w = self.on(box(name, password=password))
            self.assertEqual(self.run_plan("123456"), typer.SECRET_BOX, name)
            self.assertEqual(w.typed, [], name)
        for words in ("my cvv 123", "my card number 4111111111111111", "my upi pin 1234",
                      "my new password Hunter3"):
            w = self.on(pw_box())
            self.assertEqual(self.run_plan(words), typer.SECRET_WORDS_MSG, words)
            self.assertEqual(w.typed, [], words)

    def test_a_sign_in_challenge_page_asks_with_dots_then_types(self):
        url = "https://accounts.google.com/v3/signin/challenge/pwd"
        w = self.on(pw_box(), exe="brave.exe", title="Sign in - Google Accounts - Brave",
                    url=url)
        ask = self.run_plan("Hunter2!")
        self.assertIsInstance(ask, Confirm)
        self.assertNotIn("Hunter2!", ask.question)
        self.assertIn(redact.DOTS, ask.question)
        self.assertEqual(ask.resume(), typer.TYPED_SECRET)
        self.assertEqual(w.typed, ["Hunter2!"])
        # By voice that page is still off limits.
        w = self.on(pw_box(), secrets=False, exe="brave.exe",
                    title="Sign in - Google Accounts - Brave", url=url)
        self.assertIsInstance(self.run_plan("Hunter2!"), typer.Restricted)
        self.assertEqual(w.typed, [])


def box(name, password=False, hwnd=100):
    return {"type": "EditControl", "name": name, "aid": "", "cls": "", "password": password,
            "hwnd": hwnd, "rect": (700, 40, 1200, 80), "ltype": "edit", "help": "",
            "value_ok": not password, "readonly": False,
            "value": None if password else ""}


def pw_box():
    return box("Password", password=True)


class MiniWorld:
    """typer's Windows side, in memory (one window, one focused box)."""

    def __init__(self, focus, exe="someapp.exe", title="Sign in", url="", fg=100):
        self.fg, self.exe_name, self.title_text, self.url_text = fg, exe, title, url
        self.focus = dict(focus) if focus else None
        self.typed, self.events = [], []

    def prepare(self):
        pass

    def cls(self, hwnd):
        return ""

    def find_app(self, name):
        return 0

    def bring_up(self, hwnd):
        return True

    def focus_address(self, hwnd):
        pass

    def gaming(self):
        return False

    def foreground(self):
        return self.fg

    def is_shell(self, hwnd):
        return False

    def same_window(self, a, b):
        return bool(a) and a == b

    def exe(self, hwnd):
        return self.exe_name

    def title(self, hwnd):
        return self.title_text

    def url(self, hwnd):
        return self.url_text

    def rect(self, hwnd):
        return (0, 0, 1920, 1080)

    def focused(self):
        return dict(self.focus) if self.focus else None

    def native_boxes(self, hwnd):
        return []

    def set_focus(self, b):
        return False

    def page_targets(self, hwnd):
        return []

    def click(self, x, y):
        self.events.append(("click", x, y))

    def select_all(self):
        self.events.append("ctrl+a")

    def type_text(self, text):
        self.typed.append(text)

    def enter(self):
        self.events.append("enter")

    def sleep(self, s):
        pass


class ToolsSecretEmailTest(ToolsDeleteTest):
    def test_voice_refuses_password_and_email_goals(self):
        for goal in ("log in to Netflix with password Hunter2!",
                     "Click Send on the open email draft to a@b.com"):
            self.assertEqual(self.t.plan("screen_task", {"goal": goal}).run(), agent.HARD_MSG)
        self.assertEqual(FakeTask.made, [])

    def test_telegram_grants_secret_email_and_any(self):
        self.t.remote = self.t.secrets_allowed = self.t.email_allowed = True
        self.t.plan("screen_task", {"goal": "log in to Netflix with password Hunter2!"}).run()
        self.assertEqual([g.kind for g in FakeTask.made[-1].grants], ["secret", "any"])
        self.t._run_screen("Click Send on the open email draft to a@b.com")
        self.assertEqual([g.kind for g in FakeTask.made[-1].grants],
                         ["secret", "email", "any"])

    def test_telegram_still_refuses_money_changes_and_posts(self):
        self.t.remote = self.t.secrets_allowed = self.t.email_allowed = True
        for goal in ("pay 500 rupees to Rohan", "type my card number 4111 on the page",
                     "change my password to Hunter3", "post this photo on instagram",
                     "enter my UPI PIN 1234"):
            self.assertEqual(self.t.plan("screen_task", {"goal": goal}).run(), agent.HARD_MSG,
                             goal)
        self.assertEqual(FakeTask.made, [])

    def test_email_draft_is_sent_from_telegram_only(self):
        from jarvis import defaults
        browsed = []
        self.t._browse = browsed.append
        with mock.patch.object(defaults, "resolve", return_value="gmail"), \
                mock.patch.object(defaults, "get", return_value="gmail"):
            plan = self.t.plan("email_draft", {"subject": "Hi", "body": "See you at 5",
                                               "to": "rohan@example.com"})
            out = plan.run()
            self.assertIn("press Send yourself", out)          # voice: never sent
            self.assertEqual(FakeTask.made, [])
            self.t.remote = self.t.email_allowed = True
            out = self.t.plan("email_draft", {"subject": "Hi", "body": "See you at 5",
                                              "to": "rohan@example.com"}).run()
        self.assertEqual(out, "Sent the email to rohan@example.com.")
        (task,) = FakeTask.made
        self.assertTrue(task.goal.startswith(tools.Tools.SEND_DRAFT_GOAL))
        self.assertIn("email", [g.kind for g in task.grants])
        self.assertEqual(len(browsed), 2)

    def test_no_address_no_send(self):
        from jarvis import defaults
        self.t._browse = lambda url: None
        self.t.remote = self.t.email_allowed = True
        with mock.patch.object(defaults, "resolve", return_value="gmail"), \
                mock.patch.object(defaults, "get", return_value="gmail"):
            out = self.t.plan("email_draft", {"subject": "Hi", "body": "x", "to": "Rohan"}
                              ).run()
        self.assertIn("didn't send it", out)
        self.assertEqual(FakeTask.made, [])


class AgentSecretEmailTest(AgentDeleteTest):
    def setUp(self):
        redact.clear()
        self.addCleanup(redact.clear)

    def type_call(self, t):
        return block("tool_use", id="t1", name="type", toolset_name="computer",
                     input={"text": t})

    def test_password_typed_only_with_the_grant_and_exactly(self):
        goal = "log in to Netflix with password Hunter2!"
        d = FakeDesktop(title="Netflix - Brave", url="www.netflix.com/login")
        d.focus = {"type": "EditControl", "name": "Password", "password": True, "hwnd": HWND}
        res, client = self.run_task([[self.type_call("Hunter2!")], [text("DONE: in")]], d,
                                    goal=goal)
        self.assertEqual(d.typed, [])                            # voice: refused
        d.typed.clear()
        res, client = self.run_task([[self.type_call("Hunter2")], [text("CANT: no")]], d,
                                    goal=goal, grants=[{"kind": "secret"}])
        self.assertEqual(d.typed, [])                            # not exactly the task's
        res, client = self.run_task([[self.type_call("Hunter2!")], [text("DONE: in")]], d,
                                    goal=goal, grants=[{"kind": "secret"}])
        self.assertEqual(d.typed, ["Hunter2!"])
        self.assertEqual(redact.mask("Hunter2!"), redact.DOTS)

    def test_money_and_new_password_boxes_refused_with_the_grant(self):
        for name, pw in (("Card number", False), ("CVV", False), ("UPI PIN", True),
                         ("New password", True)):
            d = FakeDesktop(title="Netflix - Brave", url="www.netflix.com/login")
            d.focus = {"type": "EditControl", "name": name, "password": pw, "hwnd": HWND}
            res, client = self.run_task([[self.type_call("4111")], [text("CANT: no")]], d,
                                        goal="type 4111", grants=[{"kind": "secret"}])
            self.assertEqual(d.typed, [], name)

    def test_challenge_page_opens_only_with_the_secret_grant(self):
        url = "accounts.google.com/v3/signin/challenge/pwd"
        d = FakeDesktop(title="Sign in - Google Accounts - Brave", url=url)
        res, client = self.run_task([[click(300, 200)]], d)
        self.assertEqual((res.done, client.sent), (False, []))   # blocked before looking
        d = FakeDesktop(title="Sign in - Google Accounts - Brave", url=url)
        res, client = self.run_task([[click(300, 200)], [text("DONE: ok")]], d,
                                    grants=[{"kind": "secret"}, {"kind": "any"}])
        self.assertTrue(res.done, res)
        self.assertEqual(len(d.clicks), 1)

    def test_email_send_only_with_the_email_grant(self):
        mail = dict(title="Compose - Gmail - Brave", url="mail.google.com/mail/?view=cm")
        d = FakeDesktop(**mail)
        d.labels[(400, 250)] = [("ButtonControl", "Send")]
        res, client = self.run_task([[click(300, 200)], [text("CANT: no")]], d,
                                    goal="Click Send on the open email draft")
        self.assertEqual(d.clicks, [])                           # voice: look only
        d = FakeDesktop(**mail)
        d.labels[(400, 250)] = [("ButtonControl", "Send")]
        res, client = self.run_task([[click(300, 200)], [text("DONE: sent")]], d,
                                    goal="Click Send on the open email draft",
                                    grants=[{"kind": "email"}])
        self.assertTrue(res.done, res)
        self.assertEqual(len(d.clicks), 1)
        for label in ("Delete", "Post", "Buy now"):
            d = FakeDesktop(**mail)
            d.labels[(400, 250)] = [("ButtonControl", label)]
            self.run_task([[click(300, 200)], [text("CANT: no")]], d,
                          goal="Click Send on the open email draft",
                          grants=[{"kind": "email"}])
            self.assertEqual(d.clicks, [], label)

    def test_email_send_button_outside_mail_stays_refused(self):
        d = FakeDesktop(title="Contact us - Brave", url="www.example.com/contact")
        d.labels[(400, 250)] = [("ButtonControl", "Send")]
        self.run_task([[click(300, 200)], [text("CANT: no")]], d, goal="click send",
                      grants=[{"kind": "email"}])
        self.assertEqual(d.clicks, [])


# ---- the 2026-11-22 review: each finding, fixed ------------------------------------------------

class ReviewHoldsTest(HooksBase):
    def test_1_every_password_form_is_held_before_anything_runs(self):
        for text, goal in (
                ("password for netflix is Hunter2!", "Log into Netflix with password Hunter2!"),
                ("sign in to Gmail using Hunter2! as the password",
                 "Log into Gmail with the password Hunter2!"),
                ("Login to netflix. Password - Hunter2!", "Log into Netflix, password Hunter2!"),
                ("enter Hunter2! in the password box", "Type Hunter2! into the password box"),
                ("log in to instagram, pw Hunter2!", "Log in to Instagram, password Hunter2!")):
            redact.clear()
            h, app, seen = self.hooks(("screen_task", {"goal": goal}))
            with self.assertLogs("jarvis", level="INFO") as cm:
                h.run_command(text, "telegram")
                logging.getLogger("jarvis.brain").info("goal %r", goal)
            self.assertNotIn("Hunter2", "\n".join(cm.output), text)
            self.assertEqual(len(seen), 1, text)

    def test_1_no_value_found_is_refused_with_the_form(self):
        for text in ("type my password", "my gmail password is not working, open gmail",
                     "is the otp sent?"):
            h, app, seen = self.hooks()
            self.assertEqual(h.run_command(text, "telegram"), apphooks.ASK_PW_FORM, text)
            self.assertEqual(seen, [], text)
            self.assertFalse(redact.active(), text)

    def test_3_refused_words_hold_nothing_and_masks_are_whole_tokens(self):
        for text in ("reset my password now", "open my password manager",
                     "change pin code please", "turn off otp verification"):
            h, app, seen = self.hooks()
            self.assertEqual(h.run_command(text, "telegram"), apphooks.PHONE_NEVER, text)
            self.assertFalse(redact.active(), text)
        redact.hold("know")
        self.assertEqual(redact.mask("unknown, I know. KNOW"),
                         f"unknown, I {redact.DOTS}. {redact.DOTS}")
        self.assertEqual(apphooks.secret_tokens("reset my password now Gmail manager"), [])
        self.assertIn("Hunter2!", apphooks.secret_tokens("pw: Hunter2!"))
        self.assertEqual(apphooks.secret_tokens("mail rohan@x.com www.x.com"), [])

    def test_4_a_stale_stop_is_cleared_for_a_telegram_command(self):
        h, app, seen = self.hooks()
        app._cancel = threading.Event()
        app._cancel.set()
        state = []
        app._run_decided.side_effect = lambda *a, **k: state.append(app._cancel.is_set()) \
            or "Paused."
        self.assertEqual(h.run_command("pause the music", "telegram"), "Paused.")
        self.assertEqual(state, [False])

    def test_5_money_in_any_wording_or_in_the_brains_arguments(self):
        for text in ("order a pizza on swiggy", "order biryani from zomato",
                     "khareedo ye phone amazon se", "mangwa do ek charger amazon se",
                     "paise bhejo rohan ko", "send 500 to Rohan on GPay", "transfer 500 to mom",
                     "send ₹500 to mom on phonepe", "recharge my phone for 299",
                     "book an uber to the airport", "renew my netflix",
                     "add the iphone to cart and complete the order",
                     "email rohan@x.com my card 4111 1111 1111 1111 exp 12/27",
                     "email rohan@x.com my bank a/c no 1234567890", "email mom@x.com my pin 4321",
                     "log into hdfcbank.com with password Hunter2!"):
            h, app, seen = self.hooks()
            self.assertEqual(h.run_command(text, "telegram"), apphooks.PHONE_NEVER, text)
            self.assertEqual(seen, [], text)
        for decided in (("email_draft", {"to": "r@x.com", "subject": "card",
                                         "body": "my card 4111 1111 1111 1111"}),
                        ("screen_task", {"goal": "order the cheapest charger on amazon"}),
                        ("steps", {"steps": [{"tool": "web_search", "args": {"query": "x"}},
                                             {"tool": "screen_task",
                                              "args": {"goal": "pay the bill"}}]})):
            h, app, seen = self.hooks(decided)
            self.assertEqual(h.run_command("do the usual thing", "telegram"),
                             apphooks.PHONE_NEVER, decided)
            self.assertEqual(seen, [], decided)
        for text in ("send hi to Rohan on whatsapp", "turn on the ac", "open amazon",
                     "transfer the file to my phone", "send 5 photos to mom"):
            self.assertIsNone(agent.remote_refusal(text), text)

    def test_6_a_password_is_never_emailed_or_messaged(self):
        h, app, seen = self.hooks()
        self.assertEqual(h.run_command("email papa@x.com my hdfc login password Hunter2!",
                                       "telegram"), apphooks.PHONE_NEVER)
        for decided in (("email_draft", {"to": "p@x.com", "subject": "wifi",
                                         "body": "the wifi password is Hunter2!"}),
                        ("screen_task", {"goal": "send it", "message": "otp 482913",
                                         "to": "Mom"})):
            h, app, seen = self.hooks(decided)
            self.assertEqual(h.run_command("tell them the wifi details", "telegram"),
                             apphooks.NO_SECRET_OUT, decided)
            self.assertEqual(seen, [], decided)
        self.assertTrue(agent.SECRET_CHANGE.search("email my password"))

    def test_10_show_from_inside_the_telegram_command_doesnt_wait(self):
        h, app, seen = self.hooks()
        app._flash, app._forward_away = mock.Mock(), mock.Mock()
        app._handle_done, app.listener, app.follow_up = False, None, None
        app._run_decided.side_effect = lambda *a, **k: h.show("Timer set.") or "Done."
        with mock.patch.object(h, "_wait_free", side_effect=AssertionError("waited")):
            self.assertEqual(h.run_command("set a timer", "telegram"), "Done.")
        app._flash.assert_called_once()

    def test_11_masks_any_case_and_tracebacks(self):
        redact.hold("Hunter2!")
        self.assertEqual(redact.mask("HUNTER2! hunter2!"), f"{redact.DOTS} {redact.DOTS}")
        with self.assertLogs("jarvis.x", level="ERROR") as cm:
            try:
                raise ValueError("bad Hunter2!")
            except ValueError:
                logging.getLogger("jarvis.x").exception("failed")
        self.assertNotIn("Hunter2!", "\n".join(cm.output))
        self.assertIn(redact.DOTS, "\n".join(cm.output))


class ReviewMaskFormsTest(unittest.TestCase):
    def setUp(self):
        redact.clear()
        self.addCleanup(redact.clear)

    def test_2_escaped_and_cut_forms_are_masked(self):
        pw = "Pa" + chr(92) + "ss99"
        redact.hold(pw)
        self.assertEqual(redact.mask(f"type {pw!r}"), f"type '{redact.DOTS}'")
        self.assertEqual(redact.mask(json.dumps({"goal": pw})),
                         json.dumps({"goal": redact.DOTS}, ensure_ascii=False))
        long_pw = "ThisIsAVeryLongPassphrase-1234567890-abcdefgh"
        redact.hold(long_pw)
        self.assertEqual(redact.mask(f"type {long_pw[:40]!r}"), f"type '{redact.DOTS}'")

    def test_2_agent_never_describes_a_password_box_typing(self):
        d = FakeDesktop(title="Netflix - Brave", url="www.netflix.com/login")
        d.focus = {"type": "EditControl", "name": "Password", "password": True, "hwnd": HWND}
        client = FakeClient([[block("tool_use", id="t1", name="type", toolset_name="computer",
                                    input={"text": "Zebra77?"})], [text("CANT: no")]])
        with self.assertLogs("jarvis", level="INFO") as cm:
            agent.ScreenTask("log in", None, lambda s, t=None: None, None, client=client,
                             cfg={"settle_s": 0, "sonnet_retry": False}, desktop=d,
                             sleep=lambda s: None).run()
        self.assertNotIn("Zebra77?", "\n".join(cm.output))
        self.assertEqual(d.typed, [])


class ReviewAgentTest(AgentDeleteTest):
    def test_7_a_plain_confirm_isnt_a_delete(self):
        for label, clicked in (("Confirm", 0), ("Confirm delete", 1)):
            d = FakeDesktop()
            d.labels[(400, 250)] = [("ButtonControl", label)]
            self.run_task([[click(300, 200)], [text("DONE: ok")]], d,
                          grants=[{"kind": "delete"}])
            self.assertEqual(len(d.clicks), clicked, label)


class ReviewLinkTest(LinkTest):
    def test_8_forwarded_messages_never_run(self):
        self.enable({})
        for key, val in (("forward_origin", {"type": "user"}), ("forward_from", {"id": 5}),
                         ("forward_from_chat", {"id": 6}), ("via_bot", {"id": 7})):
            m = self.msg("delete the old folder")
            m["message"][key] = val
            tg.handle(m)
        self.assertEqual(self.hooks.commands, [])
        replies = []
        while not tg._outbox.empty():
            replies.append(tg._outbox.get_nowait()[1])
        self.assertEqual(replies, [tg.NOT_TYPED] * 4)


class ReviewTyperTest(TyperTelegramTest):
    def test_a_the_password_is_taken_exactly_from_his_telegram_words(self):
        for heard, want in (("type my password is Abc123.", "Abc123."),
                            ("type my password Tr0ub4dor;", "Tr0ub4dor;")):
            w = self.on(pw_box())
            typer._tools.heard = heard
            got = typer.match(heard)
            self.assertEqual(typer.plan("type_text", got[1]).run(), typer.TYPED_SECRET)
            self.assertEqual(w.typed, [want], heard)

    def test_b_and_press_enter_is_honoured(self):
        for heard in ("type my password is Hunter2 and press enter",
                      "type the OTP 482913 and log in"):
            w = self.on(pw_box())
            typer._tools.heard = heard
            got = typer.match(heard)
            self.assertTrue(got[1]["enter"], heard)
            out = typer.plan("type_text", got[1]).run()
            self.assertEqual(out, "Typed your password and pressed Enter.", heard)
            self.assertIn("enter", w.events)

    def test_c_by_voice_a_password_box_named_in_the_words_is_refused(self):
        for said in ("type hunter2 in the password box", "type 1234 in the pin box"):
            w = self.on(box("Search"), secrets=False)
            got = typer.match(said)
            self.assertTrue(got[1].get("secret"), said)
            self.assertEqual(typer.plan("type_text", got[1]).run(), typer.SECRET_WORDS_MSG,
                             said)
            self.assertEqual(typer.plan("type_text", got[1]).label, f"Type  ·  {redact.DOTS}")
            self.assertEqual(w.typed, [], said)


if __name__ == "__main__":
    unittest.main()


class LoosenedMoneyTest(unittest.TestCase):
    """Design note: "Loosen it a bit"."""

    def test_titles_and_everyday_words_run(self):
        from jarvis.agent import money_words
        for text in ("play Pay Day", "play Money Trees by Kendrick", "search buy vs rent a house",
                     "put the files in order", "sort by order of date", "add the iphone to cart",
                     "open Bankai clips on YouTube", "renew my focus",
                     "play Order of the Phoenix"):
            self.assertFalse(money_words(text), text)

    def test_payments_still_refused(self):
        from jarvis.agent import money_words
        for text in ("order a pizza on swiggy", "order biryani from zomato", "paise bhejo rohan ko",
                     "send 500 to Rohan on GPay", "transfer 500 to mom", "recharge my phone for 299",
                     "book an uber", "renew my netflix", "add the iphone to cart and complete the order",
                     "email rohan@x.com my card 4111 1111 1111 1111 exp 12/27", "buy airpods",
                     "pay my electricity bill", "open my bank", "log into hdfcbank.com",
                     "play song and pay rohan 500", "play lofi and send 500 to mom on gpay"):
            self.assertTrue(money_words(text), text)


# ---- safety defaults, 2026-12-04 (orchestrator's choice; the owner was told) ----------------

class SafetyDefaultsTest(HooksBase):
    def test_all_letter_password_in_other_shapes_is_refused_with_the_one_form(self):
        for text in ("type my password Sunshine in the box",
                     "my password is sunshine, log into netflix",
                     "type my password in the box", "type my password here",
                     "type my password for Gmail", "type my password please"):
            h, app, seen = self.hooks(("type_text", {"text": "sunshine"}))
            out = h.run_command(text, "telegram")
            self.assertEqual(out, apphooks.ASK_PW_FORM, text)
            self.assertIn("type my password X", out)
            self.assertNotIn("Send it as", out)
            self.assertEqual(len(out.splitlines()), 1)
            self.assertEqual(seen, [], text)
        for text in ("type my password in", "type my password here", "type my password x"):
            self.assertIsNone(apphooks.letters_password(text), text)

    def test_letters_only_password_in_the_exact_form_is_accepted_and_masked(self):
        for text, pw in (("type my password sunshine", "sunshine"),
                         ("Type my password SunShine", "SunShine"),
                         ("TYPE MY PASSWORD Bluesky", "Bluesky")):
            redact.clear()
            during = []

            def result(name, args, said, pw=pw, during=during):
                # While the command runs: the island's text and any log line show dots.
                during.append(redact.mask("box: " + pw))
                logging.getLogger("jarvis.typer").info("typing %r", pw)
                return typer.TYPED_SECRET
            h, app, seen = self.hooks(("type_text", {"text": "my password " + pw}),
                                      result=result)
            with self.assertLogs("jarvis", level="DEBUG") as cm:
                out = h.run_command(text, "telegram")
                logging.getLogger("jarvis.app").info("command %r", text)
            self.assertEqual(out, typer.TYPED_SECRET, text)
            self.assertEqual(len(seen), 1, text)
            self.assertTrue(seen[0]["secrets"], text)
            self.assertNotIn(pw, "\n".join(cm.output), text)      # held before any log
            self.assertEqual(during, ["box: " + redact.DOTS], text)

    def test_letters_only_password_from_a_voice_note_is_refused(self):
        h, app, seen = self.hooks(("type_text", {"text": "my password sunshine"}))
        self.assertEqual(h.run_command("type my password sunshine", "telegram", heard=True),
                         apphooks.VOICE_PW)
        self.assertEqual(seen, [])
        self.assertFalse(redact.active())

    def test_card_length_number_is_refused_with_its_reason(self):
        for text in ("type 4111 1111 1111 1111", "type 4111-1111-1111-1111 in the box",
                     "type 378282246310005 in the search box"):
            h, app, seen = self.hooks(("type_text", {"text": "x"}))
            out = h.run_command(text, "telegram")
            self.assertEqual(out, apphooks.CARD_NO, text)
            self.assertEqual(len(out.splitlines()), 1)
            self.assertEqual(seen, [], text)
        # Other money words keep the general line; a shorter number is typed.
        h, app, seen = self.hooks()
        self.assertEqual(h.run_command("pay the electricity bill", "telegram"),
                         apphooks.PHONE_NEVER)
        h, app, seen = self.hooks(("type_text", {"text": "1234 5678 9012"}), result="Typed.")
        self.assertEqual(h.run_command("type 1234 5678 9012", "telegram"), "Typed.")
        self.assertEqual(len(seen), 1)

    def test_a_voice_note_never_types_a_password(self):
        for text in ("type my password Hunter2! in the box",
                     "log into netflix, password Hunter2!", "enter the otp 482913"):
            h, app, seen = self.hooks(("type_text", {"text": "Hunter2!"}))
            redact.clear()
            self.assertEqual(h.run_command(text, "telegram", heard=True), apphooks.VOICE_PW)
            self.assertEqual(seen, [], text)
            app._decide_words.assert_not_called()
            # Its password-like words are held before the reply is built (check finding
            # M1): the "Heard:" line of the reply can never carry them.
            self.assertTrue(redact.held("482913" if "otp" in text else "Hunter2!"), text)
            self.assertNotIn("Hunter2", redact.mask(f"Heard: \"{text}\""), text)
            self.assertNotIn("482913", redact.mask(f"Heard: \"{text}\""), text)
        # A heard command with no password word still runs, but never with the password
        # box allowed; a typed one keeps it (put back after both).
        h, app, seen = self.hooks(("type_text", {"text": "hello"}), result="Typed.")
        self.assertEqual(h.run_command("type hello in the box", "telegram", heard=True),
                         "Typed.")
        self.assertFalse(seen[0]["secrets"])
        self.assertEqual(h.run_command("type hello in the box", "telegram"), "Typed.")
        self.assertTrue(seen[1]["secrets"])
        self.assertFalse(app.tools.secrets_allowed)
        # The typed password still works.
        h, app, seen = self.hooks(("type_text", {"text": "Hunter2!"}), result="Typed.")
        self.assertEqual(h.run_command("type my password Hunter2! in the box", "telegram"),
                         "Typed.")
        self.assertTrue(seen[0]["secrets"])


class JoinFixesTest(HooksBase):
    """The independent check's findings M1 and M2 (join 2026-12-04). Made-up passwords."""

    def test_m2_a_letters_only_password_is_held_for_its_own_run_only(self):
        seen_in_run = []

        def result(name, args, said):
            seen_in_run.append((redact.held("spotify"), redact.in_run(),
                                redact.mask("Typed spotify into the box")))
            return "Typed spotify into the box"       # a reply that would show it
        h, app, seen = self.hooks(("type_text", {"text": "my password spotify"}),
                                  result=result)
        with self.assertLogs("jarvis", level="DEBUG") as cm:
            out = h.run_command("type my password spotify", "telegram")
        self.assertEqual(seen_in_run, [(True, True, f"Typed {redact.DOTS} into the box")])
        self.assertEqual(out, f"Typed {redact.DOTS} into the box")     # masked in the reply
        self.assertNotIn("spotify", "\n".join(cm.output).lower())      # and in the log
        # The run ended: the ordinary word works again, and nothing shows it as dots.
        self.assertFalse(redact.in_run())
        self.assertFalse(redact.held("open spotify"))
        self.assertEqual(redact.mask("Playing Spotify Wrapped on netflix"),
                         "Playing Spotify Wrapped on netflix")
        self.assertNotIn("spotify", json.dumps(h.last_remote).lower())  # the tap buttons' note
        h2, app2, seen2 = self.hooks(("open_app", {"app": "spotify"}), result="Opened Spotify.")
        self.assertEqual(h2.run_command("open spotify", "telegram"), "Opened Spotify.")
        self.assertEqual(len(seen2), 1)
        # The same sentence again is held again, before anything logs it.
        with self.assertLogs("jarvis", level="DEBUG") as cm:
            h.run_command("type my password spotify", "telegram")
        self.assertNotIn("spotify", "\n".join(cm.output).lower())

    def test_m2_the_run_ends_even_when_the_command_fails(self):
        def boom(name, args, said):
            raise RuntimeError("typing failed")
        h, app, seen = self.hooks(("type_text", {"text": "my password spotify"}), result=boom)
        with self.assertRaises(RuntimeError):
            h.run_command("type my password spotify", "telegram")
        self.assertFalse(redact.in_run())
        self.assertFalse(redact.held("open spotify"))

    def test_m2_a_password_like_secret_stays_held_for_good(self):
        h, app, seen = self.hooks(("type_text", {"text": "my password Hunter2!"}),
                                  result="Typed your password.")
        h.run_command("type my password Hunter2!", "telegram")
        self.assertTrue(redact.held("the word Hunter2! again"))
        self.assertEqual(redact.mask("Hunter2!"), redact.DOTS)
        h.run_command("Type my password SunShine", "telegram")       # a capital inside
        self.assertEqual(redact.mask("SunShine"), redact.DOTS)

    def test_m2_a_password_too_short_to_mask_is_refused_in_one_line(self):
        for text in ("type my password ab", "Type my password Zq", "type my password x"):
            h, app, seen = self.hooks(("type_text", {"text": "my password ab"}))
            with self.assertLogs("jarvis", level="DEBUG") as cm:
                logging.getLogger("jarvis.hooks").debug("start")
                out = h.run_command(text, "telegram")
            self.assertEqual(out, apphooks.PW_SHORT, text)
            self.assertEqual(len(out.splitlines()), 1)
            self.assertIn(str(redact.MIN_LEN), out)
            self.assertEqual(seen, [], text)
            app._decide_words.assert_not_called()
            self.assertNotIn(text.split()[-1], " ".join(cm.output).split(), text)
            self.assertIsNone(apphooks.letters_password(text), text)
        self.assertTrue(redact.too_short("ab"))
        self.assertFalse(redact.too_short("abc"))

    def test_m2_words_about_a_password_are_not_one(self):
        for text in ("type my password Password", "type my password otp",
                     "type my password login", "type my password submit"):
            h, app, seen = self.hooks(("type_text", {"text": "x"}))
            self.assertEqual(h.run_command(text, "telegram"), apphooks.ASK_PW_FORM, text)
            self.assertEqual(seen, [], text)
            self.assertFalse(redact.active(), text)

    def test_m2_wordlike(self):
        for w in ("sunshine", "Spotify", "NETFLIX"):
            self.assertTrue(redact.wordlike(w), w)
        for w in ("Hunter2!", "SunShine", "tR0ub4dor", "two words", "482913", ""):
            self.assertFalse(redact.wordlike(w), w)
        # Outside a run a word is kept for good, as before (nothing would end the hold).
        redact.hold("sunshine")
        self.assertTrue(redact.held("sunshine"))
        with redact.run():
            redact.hold("moonlight")
            with redact.run():                       # the reply builder's run around it
                self.assertTrue(redact.held("moonlight"))
            self.assertTrue(redact.held("moonlight"))
        self.assertFalse(redact.held("moonlight"))
        self.assertTrue(redact.held("sunshine"))

    def test_m2_typer_never_types_a_secret_too_short_to_mask(self):
        self.addCleanup(typer.disable)
        w = MiniWorld(pw_box(), exe="someapp.exe", title="Sign in", url="")
        t = SimpleNamespace(screen_allowed=True, secrets_allowed=True, heard=None)
        typer.enable({"focus_wait_s": 0.0, "check_s": 0.0, "settle_s": 0.0},
                     hooks=SimpleNamespace(cancelled=lambda: False), tools=t, world=w)
        for words in ("ab", "my password ab", "my otp is 12"):
            out = typer.plan("type_text", {"text": words}).run()
            self.assertEqual(out, redact.TOO_SHORT_MSG, words)
            self.assertIsInstance(out, typer.Restricted)
        self.assertEqual(w.typed, [])

    def test_m1_words_aimed_at_a_password_box_are_held_before_the_reply(self):
        # A voice note with no password word, but the cursor is in a password box: the
        # typer refuses the box, and the words are held so the "Heard:" line shows dots.
        h, app, seen = self.hooks(("type_text", {"text": "Zebra9!x"}),
                                  result=typer.Restricted(typer.SECRET_BOX))
        with redact.run():
            out = h.run_command("type Zebra9!x", "telegram", heard=True)
            lead = tg.heard_lead("type Zebra9!x")
        self.assertEqual(out, typer.SECRET_BOX)
        self.assertFalse(seen[0]["secrets"])
        self.assertNotIn("Zebra9", lead)
        self.assertIn(redact.DOTS, lead)
        # An ordinary typed word aimed at an ordinary box is shown back as before.
        h, app, seen = self.hooks(("type_text", {"text": "hello"}), result="Typed \"hello\".")
        with redact.run():
            out = h.run_command("type hello", "telegram", heard=True)
            lead = tg.heard_lead("type hello")
        self.assertEqual((out, lead), ("Typed \"hello\".", "Heard: \"type hello\"\n"))
