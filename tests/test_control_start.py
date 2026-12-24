"""Control mode on a stranger's PC: the first card, the switch by voice, the month's limit, no voice saved
(jarvis.control_start). No model, no network, no real config.toml."""
from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from jarvis import control_mode as cm, control_start as st, spend
from jarvis.control_talk import Money
from tests import test_control_attack2 as attack2, test_control_live as live

ROOT = Path(__file__).resolve().parent.parent


class Words(unittest.TestCase):
    def test_a_limit(self):
        for text, rs in (("Set the control mode limit to 300 rupees.", 300.0), ("set control mode's limit to \u20b91,500", 1500.0),
                         ("please make the control mode limit three hundred", 300.0), ("No limit for control mode", 0.0),
                         ("remove the control mode limit", 0.0), ("change the control mode limit", None),
                         ("raise the control mode limit to 5 dollars", 5 * spend._rate)):
            self.assertEqual(st.order(text), ("limit", rs), text)

    def test_off_for_good(self):
        for text in ("Turn off control mode for good", "switch control mode off permanently."):
            self.assertEqual(st.order(text), ("off", None), text)

    def test_other_words_are_no_such_order(self):
        for text in ("open control mode", "turn off control mode", "exit control mode", "set the volume limit to 30", "",
                     "what is the control mode limit", "tell Riya that control mode has a limit of 300", "turn off the light for good"):
            self.assertIsNone(st.order(text), text)


class Card(unittest.TestCase):
    def card(self, cloud=False, voice=False, **mode):
        return st.card({"control_mode": {"remind_rs": 50.0, "limit_rs": 500.0, **mode}}, cloud, voice)

    def test_it_says_what_he_must_know(self):
        text = self.card()
        for part in ("Claude gets your words", "blanked", "$0.10", "\u20b950", "\u20b9500", "your own Claude key", "Terminate", "\"allowed\"", "what anyone says near this PC",
                     "Set up your voice", "on this PC, free, in English", "say \"Hey Jarvis, open control mode\" again"):
            self.assertIn(part, text)
        self.assertNotIn(chr(0x2014), text)

    def test_it_follows_the_settings(self):
        self.assertIn("There is no limit", self.card(limit_rs=0))
        self.assertNotIn("I tell you at every", self.card(remind_rs=0))
        self.assertIn("ElevenLabs hears you", self.card(cloud=True))
        self.assertNotIn("Set up your voice", self.card(voice=True))
        self.assertIn("turn the PC off", self.card(asks="few"))


class Write(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.toml"

    def test_only_its_own_lines_change(self):
        example = (ROOT / "config.example.toml").read_text("utf-8")
        self.path.write_text(example, "utf-8")
        self.assertTrue(st.write({"enabled": True, "offer": False, "limit_rs": 300.0, "calls": "free"}, self.path))
        was, now = tomllib.loads(example), tomllib.loads(self.path.read_text("utf-8"))
        self.assertEqual({k: v for k, v in now["control_mode"].items() if was["control_mode"][k] != v},
                         {"enabled": True, "offer": False, "limit_rs": 300, "calls": "free"})
        self.assertEqual({k: v for k, v in was.items() if k != "control_mode"}, {k: v for k, v in now.items() if k != "control_mode"})

    def test_without_a_config_the_example_is_copied_first(self):
        from jarvis import config
        with mock.patch.object(config, "LOADED_FROM", ROOT / "config.example.toml"):
            st.write({"enabled": True}, self.path)
        now = tomllib.loads(self.path.read_text("utf-8"))
        self.assertTrue(now["control_mode"]["enabled"])
        self.assertIn("llm", now)

    def test_a_file_that_cannot_be_written_is_said(self):
        self.assertFalse(st.write({"enabled": True}, self.path / "no" / "config.toml"))


class Example(unittest.TestCase):
    """What a friend starts with (config.example.toml) and what the code's own defaults keep as they were."""

    def test_the_friend_starts_careful_and_off(self):
        c = tomllib.loads((ROOT / "config.example.toml").read_text("utf-8"))["control_mode"]
        self.assertEqual((c["enabled"], c["offer"], c["asks"], c["remind_rs"], c["limit_rs"]), (False, True, "careful", 50.0, 500.0))
        self.assertEqual(c["calls"], "wake")             # what he tells others in a call is nobody's order

    def test_the_code_has_no_limit(self):
        self.assertEqual((cm.DEFAULTS["remind_rs"], cm.DEFAULTS["limit_rs"]), (50.0, 0.0))


class Limit(unittest.TestCase):
    def money(self, limit):
        return Money(50.0, ledger=lambda: [], limit_rs=limit)

    def test_over(self):
        m = self.money(100.0)
        m.add(99 / spend._rate)
        self.assertFalse(m.over())
        m.add(2 / spend._rate)
        self.assertTrue(m.over())
        m.limit = 300.0
        self.assertFalse(m.over())

    def test_none(self):
        m = self.money(0.0)
        m.add(1000.0)
        self.assertFalse(m.over())

    def test_a_new_month(self):
        now = [1766500000.0]
        m = Money(50.0, ledger=lambda: [], clock=lambda: now[0], limit_rs=100.0)
        m.add(10.0)
        self.assertTrue(m.over())
        now[0] += 31 * 86400
        self.assertFalse(m.over())


class Opens(live.Base):
    """The whole way through the app. Base switches the mode off; offer is what a friend's copy has."""
    enabled = False

    def setUp(self):
        super().setUp()
        self.app.cfg["control_mode"].update(offer=True)
        self.wrote = []
        self.box.message = lambda text, status="Jarvis", error=False, full=False: self.box.calls.append(("message", text, full))
        for p in (mock.patch.object(st, "write", side_effect=lambda c, path=None: self.wrote.append(c) or True),
                  mock.patch.object(st, "READ_S", 0.01),
                  mock.patch("jarvis.control_brain.Wire.usable", return_value=True),
                  mock.patch("jarvis.control_talk.Talk.make", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, text="Open control mode.", **meta):
        self.app.handle(text, {"alt": text.lower(), "strong": True, **meta})

    def test_first_the_card_then_the_mode(self):
        self.ask()
        self.assertIsNone(self.app.control)
        self.assertEqual((self.wrote, self.brain_calls), ([], []))
        shown = [c for c in self.box.calls if c[0] == "message" and "Claude gets your words" in c[1]]
        self.assertTrue(shown and shown[0][2], self.box.calls)          # whole, never cut after three lines
        self.ask()
        self.assertIsNotNone(self.app.control)
        self.assertEqual(self.wrote, [{"enabled": True, "offer": False, "limit_rs": 500.0, "calls": "wake"}])
        self.assertTrue(self.app.cfg["control_mode"]["enabled"])

    def test_his_own_limit_is_kept(self):
        self.app.cfg["control_mode"].update(limit_rs=0, calls="free")
        self.ask()
        self.ask()
        self.assertEqual(self.wrote, [{"enabled": True, "offer": False, "limit_rs": 0, "calls": "free"}])

    def test_too_late_is_the_card_again(self):
        self.ask()
        self.app.control_card_at -= st.AGAIN_S + 1
        self.ask()
        self.assertIsNone(self.app.control)
        self.assertEqual(self.wrote, [])

    def test_an_unsure_wake_neither_shows_nor_opens(self):
        self.ask(unsure=True)
        self.assertIsNone(getattr(self.app, "control_card_at", None))

    def test_the_dashboards_tick_still_shows_the_card_once(self):
        self.app.cfg["control_mode"]["enabled"] = True
        self.ask()
        self.assertIsNone(self.app.control)
        self.ask()
        self.assertIsNotNone(self.app.control)

    def test_no_claude_key(self):
        with mock.patch("jarvis.control_brain.Wire.usable", return_value=False):
            self.ask()
            self.ask()
        self.assertIsNone(self.app.control)
        self.assertTrue(any("needs your Claude key" in str(c) for c in self.box.calls))

    def test_the_limit_by_voice(self):
        self.ask("Set the control mode limit to 300 rupees.")
        self.assertEqual(self.wrote, [{"limit_rs": 300.0}])
        self.assertEqual((self.app.cfg["control_mode"]["limit_rs"], self.brain_calls), (300.0, []))
        self.ask("Set the control mode limit.")
        self.assertEqual(len(self.wrote), 1)

    def test_off_for_good(self):
        self.app.cfg["control_mode"].update(enabled=True, offer=False)
        self.ask("Turn off control mode for good.")
        self.assertEqual(self.wrote, [{"enabled": False, "offer": True}])


class NoVoiceSaved(unittest.TestCase):
    """Paying and deleting for good want the friend's own voice, as the owner's. With none saved nobody can be known by
    it: he is told so at once and nothing waits. With one saved, and for every other step, nothing changes."""

    def ask(self, step, voiceless):
        from types import SimpleNamespace as NS
        from jarvis import control_allow as allow, control_brain as cb
        from jarvis.control_parts import Done
        from jarvis.control_talk import Talk
        talk = Talk.__new__(Talk)
        notes = []
        talk.permit, talk.old, talk.voiceless = allow.Permit(), None, voiceless
        talk.conv = NS(unasked=lambda: None, tidy_up=lambda: None)
        talk.app, talk.control, talk.clear_box = NS(follow_up=None), NS(note=notes.append), lambda: None
        talk._ask_ok(cb.Outcome("confirm", confirm=Done(False, "", ask=step.line, step=step)), "pay it")
        return talk, notes

    def test_it(self):
        from jarvis.control_parts import Step
        pay = Step("B", "Pay \u20b9500 to Asha", "k", True, False)
        gone = Step("B", "Delete a.txt for good", "k", False, True)
        send = Step("B", "Send \"hi\" to Asha", "k", False, False)
        for step in (pay, gone):
            talk, notes = self.ask(step, st.VOICE)
            self.assertFalse(talk.permit.waits)
            self.assertIsNone(talk.app.follow_up)
            self.assertIn("Not done", notes[0])
            self.assertIn("Set up your voice", notes[0])
            talk, notes = self.ask(step, "")                 # his voice is saved: asked as ever
            self.assertTrue(talk.permit.waits)
            self.assertEqual(notes, [])
        self.assertTrue(self.ask(send, st.VOICE)[0].permit.waits)


class ThroughTheApp(attack2.SendBase):
    """The same through the listener and the app: what opening the mode finds on this PC decides."""

    def test_a_grave_step_is_told_at_once_and_an_ordinary_one_waits(self):
        with mock.patch("jarvis.control_voice.missing", return_value=True):
            self.begin()
        self.part.step = {"money": True}
        self.tell("message asha hi", [("send", {})])
        self.assertEqual((self.talk.permit.waits, self.part.sent), (False, []))
        self.assertIn("Set up your voice", str(self.box.calls))
        self.part.step = {}
        self.tell("message asha hi", [("send", {})])
        self.assertTrue(self.talk.permit.waits)


if __name__ == "__main__":
    unittest.main()
