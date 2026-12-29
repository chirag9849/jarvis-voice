"""A newcomer's first ten minutes (2026-12-25): the one first-start card, and what is wrong in plain words with one
next step (microphone, Claude's key, credit, internet). Fakes only: no mic, no model, no network, no data/."""
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from jarvis import app, autostart, cloud_brain, commands_page, config, credit, enroll, firstrun, listener, micwatch, spend, wake_train
from jarvis.config import DEFAULTS
from tests.test_autostart import CFG, Clock
from tests.test_robustness import FakeOverlay

LLM = dict(DEFAULTS["llm"], port=0, backend="claude", claude_model="claude-haiku-5-5", backup="off")


class Box(FakeOverlay):
    def message(self, text, status="Jarvis", error=False, full=False):
        super().message(text, status, error)


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.data.mkdir()
        for p in (mock.patch.object(config, "DATA_DIR", self.data),
                  mock.patch.object(micwatch, "blocked", lambda: False)):
            p.start()
            self.addCleanup(p.stop)

    def ear(self, blocks=2, **more):
        """A listener whose mic delivers `blocks` blocks, then stops."""
        ear = listener.Listener.__new__(listener.Listener)
        ear._running, ear.state, ear.overlay, ear.cfg = True, "idle", Box(), {"audio": {"mic_watch": False}}
        ear._follow_request, ear._step = None, lambda x, app: None
        ear.__dict__.update(more)
        left = [blocks]

        def read(n):
            left[0] -= 1
            ear._running = left[0] > 0
            return np.zeros((n, 1), np.float32), False
        ear._open_stream = lambda: types.SimpleNamespace(read=read, close=lambda: None)
        return ear


class Card(Folder):
    CFG = {"commands": {"log": "data/command_log.jsonl"}}

    def ready(self, brain=None):
        """What the app hands the listener, and what it shows itself, at the end of a start."""
        shown = []
        me = types.SimpleNamespace(
            dry_run=False, cfg=self.CFG, brain=brain, _busy=threading.Lock(), _flash=shown.append,
            listener=types.SimpleNamespace(card="", state="idle", _hide_at=0.0, start=lambda app: None),
            overlay=types.SimpleNamespace(message=lambda t, **k: shown.append(t), hide=lambda: None))
        with mock.patch.object(app.time, "sleep"):
            app.Jarvis._ready(me, "Ready.", [], None)
        return me.listener.card, shown

    def test_a_first_start_gets_the_card_and_no_other_note(self):
        self.assertEqual(self.ready(), (firstrun.CARD, []))

    def test_never_on_a_jarvis_that_was_used_before(self):          # the owner's: thousands of orders in the log
        (self.data / "command_log.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertEqual(self.ready(), ("", ["Ready."]))

    def test_once_only(self):
        ear = self.ear(card=firstrun.CARD)
        ear._run(None)
        self.assertEqual(ear.overlay.messages, [(firstrun.CARD, False)])
        self.assertGreater(ear._hide_at, 0)                         # it goes by itself
        self.assertEqual(self.ready(), ("", ["Ready."]))

    def test_it_says_at_once_that_the_key_is_missing(self):
        brain = types.SimpleNamespace(start_trouble=lambda: cloud_brain.NO_KEY_START)
        self.assertEqual(self.ready(brain)[0], firstrun.CARD + "\n" + cloud_brain.NO_KEY_START)

    def late_note(self, state="idle", busy=False):
        """The card went up while Claude was still being checked; then the check finds no key."""
        brain = types.SimpleNamespace(start_trouble=lambda: cloud_brain.NO_KEY_START)
        check = types.SimpleNamespace(join=lambda: setattr(ear, "card", ""))
        ear = types.SimpleNamespace(card="", state=state, _hide_at=0.0, start=lambda app: None)
        flashed, lock = [], threading.Lock()
        if busy:
            lock.acquire()
        me = types.SimpleNamespace(dry_run=False, cfg=self.CFG, brain=brain, _busy=lock,
                                   _flash=flashed.append, listener=ear)
        app.Jarvis._ready(me, "Ready.", [], check)
        return ear.card, flashed

    def test_a_card_already_shown_is_not_set_again_and_only_the_note_follows(self):
        self.assertEqual(self.late_note(), ("", [cloud_brain.NO_KEY_START]))

    def test_that_late_note_never_covers_a_command(self):
        self.assertEqual(self.late_note(state="listening"), ("", []))
        self.assertEqual(self.late_note(busy=True), ("", []))

    def test_it_waits_for_the_microphone(self):
        with mock.patch.object(micwatch, "blocked", lambda: True):
            ear = self.ear(card=firstrun.CARD)
            ear._run(None)
        self.assertEqual(ear.overlay.messages, [(micwatch.BLOCKED, True)])
        self.assertEqual(ear.card, firstrun.CARD)                   # still to come
        self.assertTrue(firstrun.is_first(self.CFG))

    def test_not_over_a_command(self):
        ear = self.ear(card=firstrun.CARD, state="listening")
        ear._run(None)
        self.assertEqual(ear.overlay.messages, [])


class Tour(Folder):
    """The tour opens by itself once: on a friend's PC (the public copy), when the microphone first works."""

    def start(self, friend=True):
        """One start of Jarvis with a working microphone. What it opened."""
        opened, card = [], firstrun.CARD if firstrun.is_first(Card.CFG) else ""
        with mock.patch.object(config, "EXAMPLE_FALLBACK", friend), mock.patch.object(firstrun, "threading", Now), \
                mock.patch.object(commands_page, "FILE", self.data / "commands.html"):
            commands_page.enable({}, opener=lambda url, title: opened.append(url))
            self.addCleanup(commands_page.disable)
            self.ear(card=card)._run(None)
        return [url.rsplit("/", 1)[1] for url in opened]

    def test_opens_at_the_first_start_and_never_again(self):        # seen, skipped or closed: it is the start that counts
        self.assertEqual([self.start(), self.start(), self.start()], [["commands.html#tour"], [], []])

    def test_never_by_itself_on_the_authors_own(self):
        self.assertEqual(self.start(friend=False), [])

    def test_not_after_an_update_of_a_jarvis_in_use(self):
        (self.data / "command_log.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertEqual(self.start(), [])

    def test_a_folder_that_keeps_nothing_opens_it_at_no_start(self):      # else it would open at every one
        with mock.patch.object(firstrun, "_marker", lambda: self.data / "none" / "x"), self.assertLogs("jarvis", "WARNING"):
            self.assertEqual(self.start(), [])


class Now:
    """threading, on the spot."""
    @staticmethod
    def Thread(target, daemon):                                         # noqa: N802
        return types.SimpleNamespace(start=target)


class Microphone(Folder):
    def test_a_mic_that_never_worked_is_said_soon_and_one_that_did_keeps_its_time(self):
        for worked, soonest, latest in ((False, 8, 14), (True, 30, 36)):
            c, ear = Clock(), self.ear(_mic_worked=worked)
            told = []
            ear._open_stream = mock.Mock(side_effect=RuntimeError("Error querying device -1"))
            ear._say_mic_gone = lambda app, now, error: (told.append((now - 1000, error)),
                                                         setattr(ear, "_running", False))
            with mock.patch.object(listener.time, "monotonic", c), mock.patch.object(listener.time, "sleep", c.sleep), \
                    mock.patch.object(listener, "_refresh_devices"), self.assertLogs("jarvis", "ERROR"):
                ear._run(None)
            self.assertTrue(soonest <= told[0][0] <= latest, told)
            self.assertEqual(micwatch.gone_text(told[0][1]), micwatch.NO_MIC)

    def test_what_is_wrong(self):
        self.assertEqual(micwatch.gone_text("Error querying device -1"), micwatch.NO_MIC)
        self.assertEqual(micwatch.gone_text(OSError("busy")), micwatch.GONE)
        with mock.patch.object(micwatch, "blocked", lambda: True):
            self.assertEqual(micwatch.gone_text("Error querying device -1"), micwatch.BLOCKED)

    def test_a_headset_is_nobodys_missing_mic(self):
        for wanted, notes in (("Microphone", 0), ("Lenovo FHD Webcam", 1)):
            ear = self.ear(cfg={"audio": {"device": wanted}}, _on_fallback=False)
            del ear._open_stream
            with mock.patch.object(listener, "find_input_device", return_value=(None, False)), \
                    mock.patch.object(listener.sd, "query_devices", return_value={"name": "Headset (Buds)"}), \
                    mock.patch.object(listener, "open_mic"):
                ear._open_stream()
            self.assertEqual(len(ear.overlay.messages), notes, wanted)


@unittest.skipUnless(hasattr(__import__("ctypes"), "windll"), "reads the Windows registry")
class Blocked(unittest.TestCase):
    def test_any_of_the_three_switches(self):
        import winreg
        for off in range(4):                                        # 3 = all on
            asked = []

            def value(key, name):
                asked.append(name)
                return ("Deny" if len(asked) - 1 == off else "Allow"), 1
            with mock.patch.object(winreg, "OpenKey"), mock.patch.object(winreg, "QueryValueEx", value):
                self.assertEqual(micwatch.blocked(), off < 3)
        with mock.patch.object(winreg, "OpenKey", side_effect=FileNotFoundError):
            self.assertFalse(micwatch.blocked())


class StartButton(unittest.TestCase):
    def wait(self, signed_in):
        c = Clock()
        autostart.wait_for_sign_in({"audio": CFG["audio"]}, mic=lambda: False, net=lambda: False, running=lambda: False,
                                   signed_in=lambda: signed_in, sleep=c.sleep, clock=c)
        return c.slept

    def test_no_empty_screen_after_pressing_start(self):
        self.assertEqual(self.wait(False), 0)

    def test_at_sign_in_it_waits_as_before(self):
        self.assertGreaterEqual(self.wait(True), 90)

    def test_any_mic_will_do_when_none_is_named(self):
        import sounddevice as sd
        with mock.patch.multiple(sd, _terminate=mock.DEFAULT, _initialize=mock.DEFAULT,
                                 query_hostapis=lambda: [{"name": "Windows WASAPI"}],
                                 query_devices=lambda: [{"name": "Headset (Buds)", "max_input_channels": 1, "hostapi": 0}]):
            self.assertTrue(autostart.mic_ready("Microphone"))
            self.assertFalse(autostart.mic_ready("Lenovo FHD Webcam"))


class APIConnectionError(Exception):
    pass


def refusal(status, kind="", message=""):
    e = RuntimeError(message)
    e.status_code, e.body = status, {"error": {"type": kind, "message": message}} if kind else None
    return e


class Claude(unittest.TestCase):
    CASES = [(refusal(401, "authentication_error", "invalid x-api-key"), "key"),
             (refusal(400, "invalid_request_error", "Your credit balance is too low"), "credit"),
             (refusal(429, "rate_limit_error", "slow down"), "busy"), (refusal(403), "network")]

    def test_each_cause_has_its_own_words(self):
        for err, why in self.CASES:
            self.assertEqual(cloud_brain.trouble(err), cloud_brain.TROUBLE[why])
        self.assertEqual(cloud_brain.trouble(APIConnectionError("x")), cloud_brain.OFFLINE)
        for other in (None, ValueError("x"), refusal(500, "api_error", "x")):
            self.assertIsNone(cloud_brain.trouble(other))

    def failed(self, backup, err):
        shown = []
        me = types.SimpleNamespace(brain=types.SimpleNamespace(backup=backup), road=None,
                                   _flash=lambda t, **k: shown.append(t))
        with mock.patch.object(app.log, "exception"):
            app.Jarvis._brain_failed(me, "order pizza", {}, 0.0, err)
        return shown[0]

    def test_the_box_says_it_after_an_order(self):
        err = RuntimeError("Claude isn't ready")
        err.__cause__ = self.CASES[0][0]
        self.assertEqual(self.failed(None, err), '"order pizza"\n' + cloud_brain.TROUBLE["key"])
        self.assertIn("nothing was done", self.failed(None, ValueError("x")))

    def brain(self):
        for p in (mock.patch.object(spend, "paused", lambda api: False), mock.patch.object(credit, "mark_empty")):
            p.start()
            self.addCleanup(p.stop)
        return cloud_brain.ClaudeBrain(dict(LLM))

    def test_after_a_start(self):
        b = self.brain()
        self.assertIsNone(b.start_trouble())                       # still getting ready
        b.start_error = self.CASES[1][0]
        self.assertEqual(b.start_trouble(), cloud_brain.TROUBLE["credit"])
        b.no_key = True
        self.assertEqual(b.start_trouble(), cloud_brain.NO_KEY_START)


class SetupWindows(Folder):
    def test_a_failure_says_what_to_do(self):
        for module, run in ((enroll, lambda o: enroll.run(o, {}, None, threading.Event())),
                            (wake_train, lambda o: wake_train.run(o, {}))):
            box = Box()
            with mock.patch.object(enroll, "Recorder", side_effect=OSError("Error querying device -1")), \
                    mock.patch.object(module.time, "sleep"), self.assertLogs("jarvis", "ERROR"):
                run(box)
            self.assertEqual(box.messages[-1], (micwatch.setup_failed("x", "querying device -1"), True))
            self.assertIn("find a microphone", box.messages[-1][0])


if __name__ == "__main__":
    unittest.main()
