"""Control mode on the real listener and the real app (jarvis.control_live): sound blocks go
in at Listener._step, actions come out at Tools.plan. Only the edges are fakes: recognisers,
wake models, ElevenLabs, Claude, the box, the ducker. No mic, no models, no network, nothing
on his screen, media or volume, no writes under data/."""
import json
import logging
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import control_live, control_mode as cm, fastlane, listener, progress, timing
from jarvis.tools import Confirm, Plan
from test_rewake import FakeFinal, FakePC, block, make_listener
from test_stress_helpers import FakeOverlay, FakeTools, make_app, quiet_logs

WAIT = 5.0


class Box(FakeOverlay):
    def __init__(self):
        super().__init__()
        self.steady_text = []

    def steady(self, text):
        self.steady_text.append(text)


class Final(FakeFinal):
    """Parakeet: hears `now`."""
    def __init__(self):
        super().__init__()
        self.now = ""

    def decode_stream(self, st):
        st.result.text = self.now


class Live:
    """One ElevenLabs session."""
    live, skipped, terms, command, ms, seconds, partial = True, "", (), None, 100.0, 0.0, ""

    def __init__(self, text, error=None):
        self.answer, self.fail = text, error
        self.sent, self.text, self.error, self.done = 0, "", None, False
        self.cancelled = False
        self.partials = []

    def feed(self, x):
        self.sent += len(x)

    def finish(self):
        self.text, self.error, self.done = self.answer, self.fail, True

    def wait(self, s):
        return self.done

    def cancel(self, why):
        self.cancelled = True

    def close(self):
        pass


class Scribe:
    live, wait_s = True, 0.2

    def __init__(self):
        self.calls, self.now, self.error = [], "", None

    def open_live(self, memory=None):
        self.calls.append(Live(self.now, self.error))
        return self.calls[-1]

    def available(self):
        return True

    def names_only(self, terms):
        return ()

    def outcome(self, ok):
        pass

    def sent_today(self):
        return 0.0

    def redact(self, text):
        return text


class PC(FakePC):
    call = None

    def call_app(self):
        return self.call


class Tools(FakeTools):
    """An action called with {"hold": True} runs until the test lets go of it."""
    def __init__(self):
        super().__init__()
        self.release, self.entered = threading.Event(), threading.Event()
        self.held = set()
        self.did = []

    def plan(self, name, args=None):
        args = dict(args or {})
        if name in self.special or name in ("ignore", "answer"):
            return super().plan(name, args)
        what = str(args.get("q") or args.get("name") or args.get("action") or name)

        def run():
            self.did.append(what)
            self.ran.append(name)
            if what in self.held:
                self.entered.set()
                self.release.wait(WAIT)
        return Plan(what, run)


from jarvis import wincontrol as _wc
_REAL_FRONT_START = _wc.front_start


class Base(unittest.TestCase):
    enabled = True
    settings: dict = {}
    esc, quiet, onset = False, None, 0.0

    def setUp(self):
        quiet_logs(self)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.brain_calls = []
        self.answers = {}
        self.tools = Tools()
        self.app = make_app(self.dir, tools=self.tools)
        self.app.brain.answer = self.think
        self.app.brain.decide = self.decide
        self.app.overlay = self.box = Box()
        self.app.cfg["control_mode"] = {"enabled": self.enabled, "hold_s": 0.8, "bare_s": 0.2, "after_s": 0.0,
                                        **self.settings}
        self.final = Final()
        lis = self.lis = make_listener(self.app, self.final)
        lis.overlay = self.box
        lis.pc_sound = self.pc = PC()
        lis.stt = {"no_speech_timeout": 5.0, "max_command": 15.0, "min_silence": 0.5}
        lis.learner, lis.echo = None, None
        lis._stock_recent = deque(maxlen=6)
        self.app.listener = lis
        self.saved = []
        lis.voicelog = SimpleNamespace(new_id=lambda: f"id{len(self.saved)}",
                                       save=lambda *a, **k: self.saved.append(a[2]))
        for p in (mock.patch("jarvis.spend.summarize", lambda *a, **k: {"apis": {}}),
                  mock.patch("jarvis.app.shared", create=True),
                  mock.patch("jarvis.media.shared", side_effect=AssertionError("real media")),
                  mock.patch.object(control_live, "_esc_down", lambda: self.esc),
                  # His PC has his voice saved. Without one paying is refused before it is asked (test_control_start).
                  mock.patch("jarvis.control_voice.missing", return_value=False),
                  # The real one reads his real front window, a thread for each start of speech: with Brave in front a
                  # hundred starts in four seconds piled up (his PC, 24 Dec). test_wincontrol has the real one.
                  mock.patch("jarvis.wincontrol.front_start", lambda world=None: {"ok": False}),
                  # The fake sound begins with its first block; a real voice up to 0.6 s before it is noticed
                  # (test_control_allow.AllowedInTime has the real figure).
                  mock.patch.object(control_live, "ONSET_S", self.onset),
                  mock.patch("jarvis.turn.make_quiet", lambda *a: self.quiet)):
            p.start()
            self.addCleanup(p.stop)
        self.app._pause_what_plays = lambda: self.paused.append(1) or []
        self.paused = []
        self.before = set(threading.enumerate())
        self.addCleanup(self.close)
        self.addCleanup(self.tools.release.set)

    def close(self):
        c = self.app.control
        self.tools.release.set()
        if c is not None:
            c.end(quiet=True)
            for t in c._threads:
                t.join(WAIT)
                self.assertFalse(t.is_alive(), t.name)
        progress.set_hold(None)

    def think(self, text):
        return self.answers.get(cm.plain(text), ("open_app", {"name": text}))

    def decide(self, text, memory, **kw):
        self.brain_calls.append((text, kw))
        return self.think(text)

    # ---- the microphone ----

    def blocks(self, n=1, speech=False):
        self.lis.vad.speech = speech
        for _ in range(n):
            self.lis._step(block(), self.app)

    def wake(self, sure=True):
        """"Hey Jarvis"."""
        self.lis._last_wake = 0.0
        if sure:
            self.lis.wake.score = 0.9
        else:
            self.lis.personal.mine = 0.99
        self.blocks(1, speech=True)
        self.lis.wake.score = self.lis.personal.mine = 0.0

    def say(self, text, wake=False, final=None, cloud=None, sure=True, settle=True, live=None):
        """He says this and stops. final: the offline recogniser's words; cloud: Scribe's."""
        self.final.now = text if final is None else final
        if getattr(self.app, "scribe", None) is not None:
            self.app.scribe.now = text if cloud is None else cloud
        if wake:
            self.wake(sure)
        self.lis.online.text = text if live is None else live
        self.blocks(12, speech=True)
        self.blocks(3)
        c, end = self.app.control, time.monotonic() + 3
        while c is not None and c._u is not None and time.monotonic() < end:
            time.sleep(0.02)                              # "open the ...": it waits longer
            self.blocks(1)
        self.lis.online.text = ""
        if settle and self.app.control is not None:
            self.settle()

    def settle(self):
        """His words are heard (the ear is idle)."""
        c = self.app.control
        done = threading.Event()
        real = c._hear
        m = SimpleNamespace(dead=False, wake=False, uid=-1, live=None, ahead=None)
        c._hear = lambda u, alt: done.set() if u is m else real(u, alt)
        c._ear.put((m, ""))
        self.assertTrue(done.wait(WAIT))
        c._hear = real

    def until(self, test, what="it"):
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            if test():
                return
            time.sleep(0.005)
        self.fail(f"{what} never happened; did {self.tools.did}, box {self.box.calls[-6:]}")

    def did(self, *what):
        self.until(lambda: self.tools.did == list(what), what)

    def idle(self):
        c = self.app.control
        self.until(lambda: c.running is None and not c.session.waiting, "idle")

    def open_mode(self):
        """As he does it: "Hey Jarvis, open control mode" through the ordinary path."""
        self.app._flash = lambda *a, **k: None            # its note takes 1.4 s to read
        self.app.handle("Open control mode.", {"alt": "open control mode", "strong": True,
                                               "gen": 0})
        del self.app._flash
        c = self.app.control
        self.assertIsNotNone(c)
        self.assertIs(self.lis.control, c)
        self.box.calls.clear()
        return c

    def log_rows(self):
        p = self.dir / "command_log.jsonl"
        return [json.loads(x) for x in p.read_text("utf-8").splitlines()] if p.exists() else []


class OffTest(Base):
    enabled = False

    def test_disabled_is_the_old_path(self):
        self.app.handle("Open control mode.", {"alt": "open control mode", "strong": True})
        self.assertIsNone(self.app.control)
        self.assertIsNone(self.lis.control)
        self.assertEqual([c[0] for c in self.brain_calls], ["Open control mode."])   # as ever
        self.assertEqual({t.name for t in set(threading.enumerate()) - self.before
                          if t.name.startswith("control")}, set())
        self.assertFalse(progress.hold())
        self.assertEqual(self.box.steady_text, [])
        # "Hey Jarvis" opens a listen, and room talk opens nothing.
        self.lis.online.text = "open the downloads folder"
        self.blocks(20, speech=True)
        self.assertEqual((self.lis.state, self.lis.online.streams), ("idle", 0))
        self.wake()
        self.assertEqual(self.lis.state, "listening")

    def test_the_default_is_off(self):
        from jarvis.config import DEFAULTS
        self.assertIs(DEFAULTS["control_mode"]["enabled"], False)
        del self.app.cfg["control_mode"]
        self.app.handle("Open control mode.", {"strong": True})
        self.assertIsNone(self.app.control)


class NotYetOpenTest(Base):
    def test_hey_jarvis_while_the_opening_note_shows(self):
        """The mode is set but the command that opened it is still in its note: a second
        "Hey Jarvis" then left the listener "busy" for good, deaf until a restart."""
        lis = self.lis
        lis.wake.score = 0.9
        lis._last_wake = 0.0
        self.blocks(1, speech=True)
        lis.wake.score = 0.0
        self.assertEqual(lis.state, "listening")
        lis.state = "busy"
        gate, noted = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        real = control_live.ControlLive.note

        def note(c, *a, **k):
            noted.set()
            gate.wait(WAIT)
            real(c, *a, **k)
        patch = mock.patch.object(control_live.ControlLive, "note", note)
        patch.start()
        self.addCleanup(patch.stop)
        gen = lis._gen
        lis._finisher = threading.Thread(target=lambda: self.app.handle(
            "Open control mode.", {"alt": "open control mode", "strong": True, "gen": gen}))
        lis._finisher.start()
        self.assertTrue(noted.wait(WAIT))
        self.wake()
        self.assertEqual(lis.state, "idle")       # control mode hears from here on
        gate.set()
        lis._finisher.join(WAIT)
        self.assertIsNotNone(self.app.control)
        self.say("open the downloads folder")
        self.until(lambda: self.tools.did, "his next request")

    def test_away_mode_hears_no_room_talk(self):
        self.open_mode()
        with mock.patch.object(self.app, "is_away", lambda: True):
            self.say("open the downloads folder")
            time.sleep(0.2)
        self.assertEqual((self.tools.did, self.brain_calls), ([], []))
        self.say("open the downloads folder")
        self.until(lambda: self.tools.did, "his request once he is back")

    def test_allowed_counts_only_after_hey_jarvis(self):
        for meta, ok in (({"strong": True}, True), ({"no_wake": True}, False),
                         ({"unsure": True}, False)):
            meta = dict(meta)
            seen = []
            with mock.patch("jarvis.app.commands.match",
                            side_effect=lambda *a, **k: seen.append(1) or None):
                entry = {}
                self.app._decide_and_act("open the downloads folder, allowed allowed", 0,
                                         None, entry, meta)
            self.assertTrue(seen)
            self.assertEqual(bool(entry.get("pre_allowed")), ok, meta)

    def test_enabled_changes_nothing_until_he_opens_it(self):
        self.app.handle("open the downloads folder", {"strong": True})
        self.app.handle("open control", {"strong": True, "unsure": True})    # maybe talk
        self.assertIsNone(self.app.control)
        self.assertEqual(self.lis._step.__func__, listener.Listener._step)
        self.wake()
        self.assertEqual(self.lis.state, "listening")


class JudgeWordsTest(unittest.TestCase):
    def test_a_yes_in_front_and_a_question_about_commands(self):
        for t in ("Yeah, pause.", "yes, play", "What commands can I do?"):
            self.assertIsNotNone(control_live.judge(t), t)
        for t in ("Yeah.", "yeah, he told me", "no, don't pause it", "yes, I saw it"):
            self.assertIsNone(control_live.judge(t), t)


    def test_short_words_for_the_pc_are_requests(self):
        for t in ("undo", "Undo that.", "reopen the tab", "dark mode on", "Bluetooth off",
                  "sign in", "new tab", "paste it"):
            self.assertIsNotNone(control_live.judge(t), t)
        for t in ("show me the weather in the morning", "like this video", "sign in to Netflix"):
            self.assertIsNotNone(control_live.judge(t), t)
        for t in ("copy him", "the dark mode", "he can sign in", "undo your belt"):
            self.assertIsNone(control_live.judge(t), t)

    def test_a_feature_phrase_is_a_request(self):
        with mock.patch("jarvis.extras.match", return_value=("screenshot", {})):
            self.assertIsNotNone(control_live.judge("take a screenshot"))

    def test_a_misheard_close_is_not_surely_the_room(self):
        for t in ("clothes calculator", "Clothes the calculator.", "please clothes notepad"):
            self.assertFalse(control_live.sure_room(t), t)
        for t in ("clothes are in the machine", "my clothes are wet", "put the clothes in the machine", "clothes on the bed please"):
            self.assertTrue(control_live.sure_room(t), t)

    def test_talk_to_people_in_the_room_is_no_request(self):
        for t in ("Turn off the fan", "Can you open the door?", "Send me the file by evening",
                  "Put the plates on the table", "darwaza band karo", "khana laga do"):
            self.assertIsNone(control_live.judge(t), t)
        for t in ("Turn wifi on", "Search for tea shops", "Open the food folder",
                  "Turn off the speaker", "Play the door song", "Close the window app"):
            self.assertIsNotNone(control_live.judge(t), t)

    def test_a_whole_request_that_ends_in_on_or_in_is_not_held(self):
        for t in ("Turn wifi on", "Type my password and sign in", "Switch the speaker on"):
            self.assertFalse(control_live.unfinished(t), t)
        for t in ("Turn on", "Open the", "Play the song in", "Set a timer for ten"):
            self.assertTrue(control_live.unfinished(t), t)


class SaidPasswordTest(Base):
    def test_a_password_being_said_is_not_shown(self):
        self.open_mode()
        self.lis.online.text = "open brave my password is hunter two"
        self.blocks(12, speech=True)
        self.assertNotIn("hunter", str(self.box.calls))

    def test_a_password_said_aloud_is_logged_nowhere(self):
        import numpy as np
        said = self.final.now = "my password is hunter2"
        self.lis._begin(0.7, 1.6)
        self.app.handle = mock.Mock()
        with self.assertLogs("jarvis", "DEBUG") as logs:
            self.lis._finish(np.full(16000, 0.3, np.float32), said, self.app, said)
        self.assertNotIn("hunter2", "\n".join(logs.output) + str(self.app.handle.call_args))
        self.assertEqual(self.saved, [])
        self.app.handle.assert_called_once()

    def test_the_hindi_pass_is_not_waited_for(self):
        import numpy as np
        asked = []
        self.app.whisper = SimpleNamespace(
            ready=True, cfg={"hindi": True}, shared=True,
            transcribe=lambda *a, **k: asked.append(k.get("language")) or self.final.now)
        for words, hindi in (("what time is it", 0), ("play side mode", 1)):
            self.final.now, asked[:] = words, []
            self.lis._begin(0.7, 1.6)
            self.app.handle = mock.Mock()
            self.lis._finish(np.full(16000, 0.3, np.float32), words, self.app, words,
                             early=control_live._Ahead(self.app, True))
            self.assertEqual(asked.count("hi"), hindi, words)


class OpeningTest(Base):
    """His trial, 22 Dec 2026: "I had to say 'open control mode' so many times"."""

    def opens(self, text, **meta):
        self.app._flash = lambda *a, **k: None
        self.app.handle(text, {"strong": True, "gen": 0, **meta})
        return self.app.control is not None

    def test_as_the_recognisers_wrote_it(self):
        self.assertTrue(self.opens("Open control mutes.", alt="open control"))

    def test_only_the_second_hearing_got_it(self):
        self.assertTrue(self.opens("Open the control.", alt="open control mode"))

    def test_the_full_phrase_after_an_unsure_wake(self):
        self.assertTrue(self.opens("Open control mode.", alt="open control mode", unsure=True))


    def test_other_ways_to_say_open_and_exit(self):
        for t in ("Can you open control mode?", "Yeah, open control mode.", "I said open control mode",
                  "Open control mode, open control mode", "Switch to control mode",
                  "go to control mode", "Open control node.", "open control model",
                  "Open controller mode", "open control"):
            self.assertTrue(cm.opens(t, ""), t)
        for t in ("Open the remote control", "turn on the controls", "control note",
                  "open the control panel", "open control center"):
            self.assertFalse(cm.opens(t, ""), t)
        for t in ("I said exit control mode", "exit control model", "terminate control mode",
                  "exit control node", "exit control moon", "exit control load",
                  "exit controlled mode", "turn control mode off", "deactivate control mode",
                  "cancel control mode", "exit control mode okay", "exit control mode thank you",
                  "exit exit", "quit"):
            self.assertTrue(cm.leaves(t) or cm.meaning(t)[0] == "end", t)
        for t in ("close controller settings", "close control menu", "exit the control room",
                  "close the control panel", "he said exit control mode", "quit Spotify",
                  "how do I exit control mode", "don't exit control mode"):
            self.assertFalse(cm.leaves(t) or cm.meaning(t)[0] == "end", t)

    def test_he_is_heard_at_once_after_it_opens(self):
        self.app._flash = mock.Mock(side_effect=AssertionError("deaf while it shows"))
        self.app.handle("Open control mode.", {"strong": True, "gen": 0})
        self.assertIsNotNone(self.app.control)
        self.say("exit control mode")
        self.until(lambda: self.app.control is None, "the exit")


class QueueTest(Base):
    def setUp(self):
        super().setUp()
        self.c = self.open_mode()

    def hold(self, text, **kw):
        """A task that runs until let go."""
        self.tools.held.add(text)
        self.say(text, **kw)
        self.assertTrue(self.tools.entered.wait(WAIT), self.box.calls[-5:])

    def test_three_requests_in_a_row_with_hey_jarvis_three_times(self):
        restart = self.app.restart_for_wake = mock.Mock()
        self.lis._second_wake = mock.Mock(side_effect=AssertionError("rule 29 in the mode"))
        self.hold("open the first folder", wake=True)
        run = self.c.running
        self.say("open the second folder", wake=True)
        self.say("open the third folder", wake=True)
        self.wake()                                       # and once with nothing after it
        self.assertIs(self.c.running, run)
        self.assertFalse(run.dropped or self.app._cancel.is_set())
        self.assertEqual(self.tools.did, ["open the first folder"])
        self.tools.release.set()
        self.did("open the first folder", "open the second folder", "open the third folder")
        self.idle()
        restart.assert_not_called()
        self.assertEqual([r["outcome"] for r in self.log_rows()][1:], ["done"] * 3)
        self.assertEqual(self.lis.state, "idle")

    def test_without_hey_jarvis_in_a_quiet_room(self):
        self.say("open the downloads folder")
        self.say("find a dal recipe")
        self.did("open the downloads folder", "find a dal recipe")
        # They read as requests on their own, so Claude's answer is trusted as after a wake.
        self.assertTrue(all(kw["sure"] for _, kw in self.brain_calls))

    def test_a_correction_during_a_step(self):
        self.answers["open the first folder"] = ("steps", {"steps": [
            {"tool": "open_app", "args": {"name": "one"}},
            {"tool": "open_app", "args": {"name": "two"}}]})
        self.tools.held.add("one")
        self.say("open the first folder")
        self.assertTrue(self.tools.entered.wait(WAIT))
        self.say("no, open the third folder")
        self.assertTrue(self.c.running.dropped)
        self.tools.release.set()
        self.did("one", "open the third folder")          # never "two"
        self.idle()
        self.assertEqual(self.tools.did, ["one", "open the third folder"])

    def test_a_correction_that_is_no_request_on_its_own(self):
        self.hold("open the first folder")
        self.say("no, the second one")
        self.tools.release.set()
        self.until(lambda: len(self.brain_calls) == 2)
        self.idle()
        text, kw = self.brain_calls[1]
        self.assertEqual(text, "the second one")
        self.assertIn("open the first folder", kw["context"])

    def test_stop_then_a_new_command(self):
        self.hold("open the first folder")
        self.say("open the second folder")
        self.say("stop")
        self.assertTrue(self.app._cancel.is_set())
        self.assertIs(self.app.control, self.c)
        self.assertIn("Stopped.", self.box.messages())
        self.tools.release.set()
        self.say("find a dal recipe")
        self.did("open the first folder", "find a dal recipe")
        time.sleep(0.6)
        self.assertEqual(len(self.tools.did), 2)          # the queue is gone (message 334)
        self.assertEqual(self.c.session.waiting, [])

    def test_terminate_at_once_and_from_the_trained_ear(self):
        self.hold("open the first folder")
        self.say("open the second folder")
        self.lis.online.text = "terminate"
        self.blocks(9, speech=True)                       # he is still talking
        self.assertTrue(self.c.running.dropped)
        self.app._heard_stop()                            # the trained ear, a moment later
        self.assertEqual(self.c.session.waiting, [])      # the queue ends with it (message 334)
        self.c._stopped_at = -1e9
        self.lis.online.text = ""
        self.blocks(3)
        self.tools.release.set()
        self.idle()
        self.tools.release.clear()
        self.tools.entered.clear()
        self.hold("open the third folder")
        self.app._heard_stop()                            # Listener.on_stop
        self.assertTrue(self.c.running.dropped)
        self.assertTrue(self.c.session.on)

    def test_dont_play_never_plays(self):
        self.say("don't play it")
        self.say("play Dark on YouTube, no, don't play it")
        self.say("don't play Dark")
        time.sleep(0.1)
        self.assertEqual(self.tools.did, [])

    def test_half_a_sentence_then_silence(self):
        self.say("open the")
        self.assertIn("open the ...", self.box.messages())
        time.sleep(1.3)
        self.assertEqual((self.tools.did, self.brain_calls), ([], []))
        self.assertIsNone(self.c.session._half)
        self.say("open the")
        self.say("downloads folder")
        self.did("open the downloads folder")

    def test_two_people_talking(self):
        for t in ("Did you see that match yesterday", "yeah it was great",
                  "we should open a new office", "I'll play cricket tomorrow",
                  "what do you want for dinner", "give me that please"):
            self.say(t)
        self.assertEqual((self.tools.did, self.brain_calls), ([], []))
        self.assertGreaterEqual(self.c.session.ignored, 6)
        self.assertEqual(self.saved, [])
        self.assertEqual(self.box.messages(), [])

    def test_one_hearing_is_enough(self):
        self.say("open the downloads folder", final="hope the downloads folder")
        self.until(lambda: self.brain_calls, "Claude's read of both")
        self.assertIn("hope", str(self.brain_calls[0]))

    def test_what_he_did_so_far_goes_to_claude(self):
        self.say("open the downloads folder")
        self.did("open the downloads folder")
        self.idle()
        self.say("open the second one")
        self.until(lambda: len(self.brain_calls) == 2)
        self.assertIn("open the downloads folder", self.brain_calls[1][1]["context"])
        self.assertNotIn("downloads", str(self.brain_calls[0][1]["context"]))

    def test_exit_while_he_is_still_talking(self):
        self.hold("open the first folder")
        self.lis.online.text = "okay exit control mode"
        self.blocks(9, speech=True)
        self.assertIsNone(self.app.control)
        self.assertIsNone(self.lis.control)

    def test_exit_misheard(self):
        self.say("exit control mood", settle=False)
        self.until(lambda: self.app.control is None, "the end")

    def test_escape_held_ends_it(self):
        self.esc = True
        time.sleep(0.3)
        self.esc = False                                  # a tap does nothing
        time.sleep(0.2)
        self.assertIsNotNone(self.app.control)
        self.esc = True
        self.until(lambda: self.app.control is None, "the end")

    def test_talk_that_only_sounded_like_a_request_is_not_kept(self):
        self.answers["open the thing mom wants"] = ("ignore", {})
        rows = len(self.log_rows())
        with self.assertLogs("jarvis", "DEBUG") as logs:
            logging.getLogger("jarvis").handlers[0].addFilter(self.c._hide)
            self.say("open the thing mom wants")
            self.until(lambda: self.brain_calls)
            self.idle()
        self.assertEqual((self.saved, len(self.log_rows())), ([], rows))
        self.assertNotIn("mom", "\n".join(logs.output))
        self.say("open the downloads folder")
        self.did("open the downloads folder")
        self.until(lambda: self.saved)
        self.assertEqual(self.saved[0]["heard"], "open the downloads folder")

    def test_a_hinglish_command(self):
        self.say("downloads folder kholo", final="downloads folder kholo")
        self.did("downloads folder kholo")

    def test_a_question_and_his_answer(self):
        self.tools.special["ask"] = lambda args, ran: Plan("", None, ask="Which folder?")
        self.answers["open my folder"] = ("ask", {})
        self.say("open my folder")
        self.until(lambda: self.c.session.asking())
        self.assertEqual(self.app._pending["question"], "Which folder?")
        self.say("the second one")
        self.did("the second one")
        self.assertIn("Which folder?", self.brain_calls[1][1]["context"])
        self.assertIsNone(self.app._pending)

    def confirm(self):
        done = []

        def plan(args, ran):
            return Plan("send it", lambda: Confirm("Send it to Mom?", lambda: done.append(1)))
        self.tools.special["whatsapp"] = plan
        self.answers["message mom i'm late"] = ("whatsapp", {})
        self.app._answer_window = lambda *a: None
        self.say("message mom I'm late")
        self.until(lambda: self.c.session.asking(), "the question")
        return done

    def test_allowed_allowed_only_in_words_said_after_the_question(self):
        done = self.confirm()
        early = cm.Heard("allowed, allowed", 0.0, time.monotonic(), uid=990)   # begun before
        self.c._do(self.c.session.hear(early))
        self.assertTrue(self.c.session.asking())
        self.assertEqual(done, [])
        self.say("allowed, allowed")
        self.until(lambda: done, "the confirmed action")

    def test_closing_needs_no_allowed_and_no_claude(self):
        """Design note: "it should close things ... more unrestricted"."""
        from jarvis import extras, wincontrol
        from tests.test_wincontrol import FakeWorld
        w = FakeWorld()
        w.add_app(400, 40, "explorer.exe", "Downloads - File Explorer", cls="CabinetWClass")
        w.add_app(300, 30, "spotify.exe", "Spotify Premium")
        w.add_app(200, 20, "notepad.exe", "todo.txt - Notepad")
        w.fg = 200
        for p in (mock.patch.object(wincontrol, "WORLD", w),
                  mock.patch.object(extras, "_on", True),
                  mock.patch.object(extras, "modules", return_value=[wincontrol])):
            p.start()
            self.addCleanup(p.stop)
        wincontrol.enable({})
        self.addCleanup(wincontrol.disable)
        self.app.extras_on = True
        self.say("close downloads folder")
        self.until(lambda: w.closed == [400], "the folder closed")
        self.idle()
        self.say("close it", wake=True)          # without it: only his last window (app._may_close)
        self.until(lambda: w.closed == [400, 200], "the window in front closed")
        self.idle()
        self.assertEqual(self.brain_calls, [])
        # The very same words from anywhere else (Telegram's path, the ordinary mode).
        entry = {}
        self.app._decide_and_act("close Spotify", 0, None, entry, {"strong": True})
        self.assertEqual(w.closed, [400, 200])
        self.assertIn("asked to confirm", entry["outcome"])

    def _front_scene(self, wake: bool, move: bool):
        """"close it" through the live path: the front window is Word when he begins; when
        `move` it is Excel by the time the words are done. Returns (world, metas seen)."""
        import time as _t
        from jarvis import extras, wincontrol
        from tests.test_wincontrol import FakeWorld
        w = FakeWorld()
        w.add_app(200, 20, "winword.exe", "essay.docx - Word")
        w.add_app(300, 30, "excel.exe", "budget.xlsx - Excel")
        w.fg = 200
        real = _REAL_FRONT_START

        def start(world=None):
            rec = real(w)
            end = _t.monotonic() + 2
            while not rec.get("ok") and _t.monotonic() < end:
                _t.sleep(0.01)
            if move:
                w.fg = 300                      # Excel comes to the front after speech began
            return rec
        for p in (mock.patch.object(wincontrol, "WORLD", w),
                  mock.patch.object(wincontrol, "front_start", start),
                  mock.patch.object(extras, "_on", True),
                  mock.patch.object(extras, "modules", return_value=[wincontrol])):
            p.start()
            self.addCleanup(p.stop)
        wincontrol.enable({})
        self.addCleanup(wincontrol.disable)
        self.app.extras_on = True
        metas = []
        orig = self.app._may_close
        self.app._may_close = lambda text, confirm, meta: (metas.append(meta.get("front0")),
                                                           orig(text, confirm, meta))[1]
        self.say("close it", wake=wake)
        return w, metas

    def test_the_front_window_changing_while_he_speaks_asks_with_and_without_the_wake_word(self):
        for wake in (True, False):
            with self.subTest(wake=wake):
                self.setUp()
                w, metas = self._front_scene(wake, move=True)
                self.until(lambda: metas, "the close decision")
                self.idle()
                self.assertEqual(w.closed, [], "Excel must not be closed")
                self.assertTrue(metas[0] and metas[0].get("hwnd") == 200, metas)

    def test_an_unchanged_front_window_closes_with_and_without_the_wake_word(self):
        for wake in (True, False):
            with self.subTest(wake=wake):
                self.setUp()
                w, metas = self._front_scene(wake, move=False)
                self.until(lambda: w.closed == [200], "the window in front closed")
                self.assertEqual(metas[0].get("hwnd"), 200)

    def test_a_new_request_instead_of_allowed(self):
        done = self.confirm()
        self.say("open the downloads folder")
        self.did("open the downloads folder")
        self.assertEqual(done, [])

    def test_an_error_on_the_mic_thread_ends_the_mode_not_jarvis(self):
        with mock.patch.object(self.c, "_open_free", side_effect=RuntimeError):
            self.blocks(2, speech=True)
        self.assertIsNone(self.app.control)
        self.wake()
        self.assertEqual(self.lis.state, "listening")

    def test_a_long_answer_makes_way_for_the_next_request(self):
        self.answers["what time is it"] = ("answer", {"text": "word " * 90})   # 30 s to read
        self.say("what time is it")
        self.until(lambda: self.c._reading, "the answer")
        self.say("open the downloads folder")
        self.did("open the downloads folder")
        self.say("what time is it")
        self.until(lambda: self.c._reading, "the answer")
        self.app._input_stop("click")                     # it goes, and nothing is paused
        self.idle()

    def test_stop_drops_the_question(self):
        self.tools.special["ask"] = lambda args, ran: Plan("", None, ask="Which folder?")
        self.answers["open my folder"] = ("ask", {})
        self.say("open my folder")
        self.until(lambda: self.c.session.asking())
        self.say("never mind")
        self.until(lambda: self.app._pending is None)
        self.assertEqual(self.c.session.asking(), "")

    def test_exit_and_shut_down(self):
        self.hold("open the first folder")
        self.say("open the second folder")
        threads = list(self.c._threads)
        self.say("exit control mode", settle=False)
        self.until(lambda: self.app.control is None)
        self.assertIsNone(self.lis.control)
        self.tools.release.set()
        for t in threads:
            t.join(WAIT)
            self.assertFalse(t.is_alive())
        self.assertEqual(self.tools.did, ["open the first folder"])
        self.assertEqual(self.box.steady_text, ["Control mode is on", None])
        self.assertFalse(progress.hold())
        self.blocks(1)
        self.wake()
        self.assertEqual(self.lis.state, "listening")     # rule 29's world again
        self.lis.state = "idle"
        self.open_mode()
        self.tools.special["jarvis_shutdown"] = lambda a, ran: Plan("", None, shutdown=True)
        self.say("shut down", settle=False)
        self.until(lambda: self.app.shutdowns)
        self.assertIsNone(self.app.control)

    def test_the_wake_that_turns_out_not_to_be_one(self):
        """An unsure wake with a check that heard no "Hey Jarvis": like any other words."""
        self.app.whisper = SimpleNamespace(ready=True, cfg={"hindi": False},
                                           transcribe=lambda *a, **k: "some talk")
        self.say("so he told me about it", wake=True, sure=False, final="so he told me about it")
        self.assertEqual((self.tools.did, self.brain_calls, self.saved), ([], [], []))


class PauseTest(Base):
    def setUp(self):
        super().setUp()
        self.c = self.open_mode()

    def test_his_click_pauses_and_continue_decides_again(self):
        """The click came before anything ran: decided again on what is in front then."""
        self.answers["close this tab"] = ("window", {"action": "one"})
        gate, thinking = threading.Event(), threading.Event()
        think = self.app.brain.decide

        def slow(text, memory, **kw):
            thinking.set()
            gate.wait(WAIT)
            return think(text, memory, **kw)
        self.app.brain.decide = slow
        self.say("close this tab")
        self.assertTrue(thinking.wait(WAIT))
        self.assertTrue(self.app._input_should_arm())
        self.app._input_stop("click")
        self.assertFalse(self.app._input_should_arm())    # one pause, not one per key
        gate.set()
        time.sleep(0.2)
        self.assertEqual(self.tools.did, [])
        self.assertTrue(self.c.session.on)
        self.answers["close this tab"] = ("window", {"action": "two"})
        self.say("continue")
        self.did("two")
        self.assertEqual(len(self.brain_calls), 2)

    def test_the_screen_agent_takes_a_fresh_look(self):
        from test_agent import FakeClient, FakeDesktop, click, text
        from jarvis import agent
        desk = FakeDesktop()
        looks = []

        def use_pc(req):
            """He clicks while Claude looks at the picture; Claude then wants to click."""
            looks.append(len(desk.captures))
            if len(looks) == 1:
                self.app._input_stop("click")
                desk.fg = 999                             # another window is in front
                threading.Timer(0.3, lambda: self.c._do(self.c.session.hear(
                    cm.Heard("continue", time.monotonic(), time.monotonic())))).start()

        client = FakeClient({}, on_create=use_pc)
        client.script = mock.MagicMock()
        turns = [[click(200, 100)], [click(210, 110)], [text("DONE: clicked")]]
        client.script.get.return_value = turns

        def plan(args, ran):
            def run():
                return agent.ScreenTask("press play", None, lambda *a: None,
                                        self.app._cancel, client=client, desktop=desk,
                                        sleep=lambda s: None).run().message
            return Plan("screen", run)
        self.tools.special["screen_task"] = plan
        self.answers["click the big button"] = ("screen_task", {"goal": "press play"})
        self.app._before_screen_task = lambda *a: None
        self.say("click the big button")
        self.until(lambda: len(looks) >= 2, "a second look")
        self.idle()
        self.assertGreater(looks[1], looks[0])            # a new picture first
        self.assertTrue(desk.brought)                     # and the task's window is back
        self.assertEqual(len(desk.clicks), 1)             # the click from the old one never ran


class SoundTest(Base):
    def setUp(self):
        super().setUp()
        self.c = self.open_mode()
        self.pc.is_playing = self.pc.media = True

    def test_a_video_talking_starts_nothing(self):
        for t in ("open the downloads folder", "play the next song", "stop", "volume 100"):
            self.say(t)
        self.assertEqual((self.tools.did, self.brain_calls), ([], []))

    def test_exit_over_the_sound_and_in_a_call(self):
        self.say("exit control mode", settle=False)
        self.assertIsNone(self.app.control)
        self.pc.is_playing = self.pc.media = False
        self.pc.call = "Zoom"
        c = self.open_mode()
        c.elsewhere = "call"
        self.say("exit control mode", settle=False)
        self.assertIsNone(self.app.control)

    def test_exit_in_the_middle_of_long_talk(self):
        self.lis.pc_sound.playing = lambda: False
        self.lis.stt["max_command"] = 0.05
        self.lis.online.text = "and then he said to me that"
        self.blocks(10, speech=True)
        time.sleep(0.1)
        self.blocks(2, speech=True)
        self.lis.online.text = "open the downloads folder"    # still the same talk
        self.blocks(9, speech=True)
        self.assertEqual((self.tools.did, self.brain_calls), ([], []))
        self.lis.online.text = "and so exit control mode"
        self.blocks(9, speech=True)
        self.assertIsNone(self.app.control)

    def test_exit_after_a_long_video_line(self):
        self.lis.stt["max_command"] = 0.05
        self.lis.online.text = "and then he said to me that"
        self.blocks(10, speech=True)
        time.sleep(0.1)
        self.blocks(2, speech=True)                       # it never goes quiet
        self.lis.online.text = "exit control mode"
        self.blocks(9, speech=True)
        self.assertIsNone(self.app.control)

    def test_one_hey_jarvis_per_command(self):
        self.say("open the downloads folder", wake=True)
        self.assertEqual(self.app.ducker.ducks, 1)
        self.did("open the downloads folder")
        self.until(lambda: not self.app.ducker.down, "the sound back up")
        self.say("open the second folder")                # the video, or him without it
        self.say("open the third folder", wake=True)
        self.did("open the downloads folder", "open the third folder")

    def test_two_at_once_keep_the_sound_down_for_his_words(self):
        self.tools.held.add("open the first folder")
        self.say("open the first folder", wake=True)
        self.assertTrue(self.tools.entered.wait(WAIT))
        self.wake()
        self.lis.online.text = self.final.now = "open the second folder"
        self.blocks(5, speech=True)
        self.tools.release.set()
        self.until(lambda: self.c.running is None, "the first one's end")
        self.assertTrue(self.app.ducker.down)             # he is still talking
        self.blocks(5, speech=True)
        self.blocks(3)
        self.did("open the first folder", "open the second folder")
        self.until(lambda: not self.app.ducker.down, "the sound back up")

    def test_terminate_over_the_sound_while_a_task_runs(self):
        self.tools.held.add("open the first folder")
        self.say("open the first folder", wake=True)
        self.assertTrue(self.tools.entered.wait(WAIT))
        self.say("open the second folder")                # a video's line is still nothing
        self.assertEqual(self.c.session.waiting, [])
        self.say("terminate")
        self.assertTrue(self.c.running.dropped)

    def test_nothing_said_after_hey_jarvis_pauses_as_ever(self):
        self.lis.stt["no_speech_timeout"] = 0.05
        self.wake()
        time.sleep(0.1)
        self.blocks(2)
        self.until(lambda: self.paused, "the pause of rule 18")

    def test_an_answer_needs_hey_jarvis_too(self):
        self.tools.special["ask"] = lambda args, ran: Plan("", None, ask="Which folder?")
        self.answers["open my folder"] = ("ask", {})
        self.say("open my folder", wake=True)
        self.until(lambda: self.c.session.asking())
        self.until(lambda: any("Hey Jarvis" in m for m in self.box.messages()))
        self.say("allowed allowed")                       # said by the video
        self.assertTrue(self.c.session.asking())
        self.say("the second one", wake=True)
        self.did("the second one")

    def test_in_a_call_his_orders_count(self):
        """Owner, 24 Dec 2026: "it should work even when I'm on calls" (a Brave tab kept the mic: nothing was taken)."""
        self.pc.is_playing = self.pc.media = False
        self.pc.call = "brave"
        self.c.elsewhere = self.c._where()
        self.assertEqual(self.c.elsewhere, "")
        self.say("open the downloads folder")
        self.did("open the downloads folder")
        n = len(self.tools.did)
        self.pc.is_playing = self.pc.media = True         # the other one speaks: never an order
        self.say("open the second folder")
        self.assertEqual(len(self.tools.did), n)
        self.say("open the second folder", wake=True)
        self.until(lambda: len(self.tools.did) == n + 1)

    def test_hey_jarvis_over_a_sound_that_is_no_media(self):
        """The other one in a Zoom call, a DJ program: only "pause" counted after "Hey Jarvis" (24 Dec 2026)."""
        self.pc.media = False
        self.say("open the downloads folder")
        self.assertEqual(self.tools.did, [])
        self.say("open the downloads folder", wake=True)
        self.did("open the downloads folder")

    def test_beside_rekordbox_and_a_tab_that_keeps_the_mic(self):
        """His PC on 24 Dec 2026, 00:58: [games] extra = ["rekordbox.exe"] and Brave on the microphone."""
        from jarvis import games
        self.pc.is_playing = self.pc.media = False
        self.pc.call = "brave"
        d = games.Detector(settings=games.Settings.from_config({"games": {"extra": ["rekordbox.exe"]}}),
                           sources=mock.Mock(list_procs=lambda: [(7, "rekordbox.exe")], notification_state=lambda: 0,
                                             foreground_pid=lambda: 7, libraries=lambda f: games.Libraries()))
        d.tick()
        with mock.patch.object(games, "_detector", d), mock.patch.object(games, "_watching", lambda: True):
            self.assertEqual((games.gpu_game(), games.is_gaming(), games.is_playing()), ("rekordbox", True, False))
            self.until(lambda: self.c._where() == "")
            time.sleep(1.2)                               # the clock has looked by itself
            self.say("open the downloads folder")
            self.did("open the downloads folder")
            d.sources.list_procs = lambda: [(7, "rekordbox.exe"), (8, "cs2.exe")]
            d.tick()
            self.assertTrue(games.is_playing())           # a real game beside it still counts
            self.until(lambda: any("A game is running" in m for m in self.box.messages()), "he is told")
            self.say("open the second folder")
            self.assertEqual(self.tools.did, ["open the downloads folder"])

    def test_a_call_a_game_and_dictation(self):
        self.c.cfg["calls"] = "wake"
        self.pc.is_playing = self.pc.media = False
        for set_it, clear in ((lambda: setattr(self.pc, "call", "Zoom"),
                               lambda: setattr(self.pc, "call", None)),
                              (lambda: setattr(self.pc, "taken", "Wispr Flow"),
                               lambda: setattr(self.pc, "taken", None))):
            n = len(self.tools.did)
            set_it()
            self.c.elsewhere = self.c._where()
            self.say("open the downloads folder")
            self.assertEqual(len(self.tools.did), n)
            if self.pc.call:
                self.say("open the second folder", wake=True)
                self.until(lambda: len(self.tools.did) == n + 1)
            clear()
            self.c.elsewhere = self.c._where()
            n = len(self.tools.did)
            self.say("open the downloads folder")         # and back to normal
            self.until(lambda: len(self.tools.did) == n + 1)


class CloudTest(Base):
    def setUp(self):
        super().setUp()
        self.app.scribe = self.scribe = Scribe()
        self.c = self.open_mode()

    def test_only_what_reads_as_a_request_leaves_the_pc(self):
        self.say("so he told me about it")
        self.assertEqual((sum(c.sent for c in self.scribe.calls), self.c.meter.seconds), (0, 0.0))
        self.assertTrue(all(c.cancelled for c in self.scribe.calls))
        self.say("open the down loads folder", cloud="Open the Downloads folder.")
        self.did("Open the Downloads folder.")
        sent = [c for c in self.scribe.calls if c.sent]
        call = sent[0]
        self.assertEqual(len(sent), 1)
        self.assertGreaterEqual(call.sent, 12 * listener.BLOCK)      # from its first word on
        self.assertAlmostEqual(self.c.meter.seconds, call.sent / listener.RATE, places=3)

    def test_connected_when_he_starts_not_when_it_reads_as_a_request(self):
        self.lis.online.text = "so"
        self.blocks(2, speech=True)
        self.assertEqual([c.sent for c in self.scribe.calls], [0])      # open, nothing sent
        self.lis.online.text = "so open the downloads folder"
        self.blocks(1)
        self.settle()
        self.c._asked_at = -1e9                           # nothing asked for a while
        n = len(self.scribe.calls)
        self.blocks(3)
        self.lis.online.text = "he told me"
        self.blocks(4, speech=True)
        self.assertEqual(len(self.scribe.calls), n)

    def test_the_second_free_look(self):
        """The live text missed it, the better free recogniser didn't."""
        self.say("hope and the folder", final="open the folder", cloud="open the folder")
        self.did("open the folder")
        self.assertEqual(len(self.scribe.calls), 1)
        self.assertGreaterEqual(self.scribe.calls[0].sent, 12 * listener.BLOCK)   # all of it

    def test_network_loss_in_the_middle_of_a_sentence(self):
        self.scribe.error = OSError("connection lost")
        self.say("open the downloads folder", cloud="")
        self.did("open the downloads folder")             # heard here, in full

    def test_the_money_limit_is_said_once_and_hearing_goes_on(self):
        self.c.meter.seconds = 1800.1
        self.say("open the first folder")
        self.say("open the second folder", wake=True)
        self.did("open the first folder", "open the second folder")
        self.assertEqual(self.scribe.calls, [])
        self.assertEqual(sum("limit" in m for m in self.box.messages()), 1)

    def test_two_idle_hours(self):
        self.say("so he told me about it")
        streams, tasks = self.lis.online.streams, len(threading.enumerate())
        for k in range(2 * 3600 * listener.RATE // listener.BLOCK // 100):
            self.blocks(97)
            if k % 9 == 0:                                # someone talks now and then
                self.lis.online.text = "so he told me about it"
                self.blocks(3, speech=True)
                self.lis.online.text = ""
        self.blocks(3)
        self.settle()
        self.assertGreater(self.lis.online.streams, streams)
        self.assertEqual((sum(c.sent for c in self.scribe.calls), self.c.meter.usd,
                          self.brain_calls), (0, 0.0, []))
        c = self.c
        self.assertEqual((c._u, c._his, c._runs, c._ear.qsize()), (None, set(), {}, 0))
        self.assertLessEqual(len(c._tail), control_live.LOOK_BACK)
        self.assertLessEqual(len(threading.enumerate()), tasks + 1)
        self.say("open the downloads folder")
        self.did("open the downloads folder")


class BesideTest(Base):
    def test_volume_runs_while_a_task_goes_on(self):
        fastlane.enable({})
        self.addCleanup(setattr, fastlane, "_ON", False)
        rows = []
        timing.enable({}, path=self.dir / "timing.jsonl", sink=rows.append)
        self.addCleanup(timing.disable)
        with mock.patch.object(fastlane, "snapshot", lambda *a, **k: fastlane.State()), \
                mock.patch.object(fastlane, "decide",
                                  lambda t, a, s: ("volume", {"name": "vol", "level": 40})
                                  if "volume" in t else None):
            self.open_mode()
            self.tools.held.add("open the first folder")
            self.say("open the first folder", wake=True)
            self.assertTrue(self.tools.entered.wait(WAIT))
            self.say("volume 40")
            self.did("open the first folder", "vol")
            self.assertFalse(self.app.control.running.dropped)
            self.tools.release.set()
            self.idle()
            self.until(lambda: len(rows) >= 2, "both timing records")
        mine = [r for r in rows if r.get("control")]
        self.assertEqual({r["tool"] for r in mine}, {"volume", "open_app"})
        for r in mine:
            self.assertEqual(r["result"], "unchecked")
            for name in ("speech", "end", "heard", "accepted", "started", "dispatch", "done"):
                self.assertIn(name, r["ms"], r)
        for k in ("folder", "volume 40"):
            self.assertNotIn(k, json.dumps(rows))


class QuietNow:
    """The short pause detector: quiet as soon as the speech stops."""
    def __init__(self, vad):
        self.vad, self.now = vad, False

    def reset(self):
        pass

    def feed(self, x):
        return 0.25 if self.now or not self.vad.speech else None


class AheadTest(Base):
    """"It is still quite slow because it's not processing at the same time"."""

    def setUp(self):
        super().setUp()
        self.quiet = QuietNow(self.lis.vad)
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False   # as his is
        self.prepared = []
        self.app.brain.prepare = self.prepare
        self.app.whisper = SimpleNamespace(ready=True, cfg={"hindi": False},
                                           transcribe=lambda *a, **k: self.final.now)
        p = mock.patch("jarvis.early.Waste", lambda: SimpleNamespace(
            left=lambda cap: True, note=lambda used, usd: self.booked.append(used)))
        p.start()
        self.addCleanup(p.stop)
        self.booked = []
        self.c = self.open_mode()

    def prepare(self, text, memory, **kw):
        self.prepared.append((text, kw))
        return self.think(text), 0.001

    def test_claude_is_asked_in_his_first_pause(self):
        self.lis.online.text = self.final.now = "open the downloads folder"
        self.blocks(12, speech=True)
        self.quiet.now = True                             # before the slower detector
        self.blocks(1, speech=True)
        self.until(lambda: self.prepared, "the early question")
        self.assertEqual(self.tools.did, [])              # it does nothing by itself
        self.blocks(3)
        self.did("open the downloads folder")
        self.assertEqual([t for t, _ in self.prepared], ["open the downloads folder"])
        self.assertEqual(self.brain_calls, [])            # not asked a second time
        self.assertTrue(self.prepared[0][1]["sure"])
        self.until(lambda: self.booked == [True], "the used answer")

    def test_a_correction_is_asked_as_it_will_be_said(self):
        got = control_live._Ahead(self.app, False)._hearings(
            {"round": 0}, "No, open the second folder.", "no open the second folder", None)
        self.assertEqual(got[0], "open the second folder.")

    def test_stopped_while_waiting_asks_nobody_again(self):
        self.app._cancel.set()
        got = self.app._ask_brain("open x", {"early": SimpleNamespace(
            take=lambda *a: None)}, None, None, {}, 0.0)
        self.app._cancel.clear()
        self.assertEqual((got, self.brain_calls), (("ignore", {}), []))

    def test_claude_is_not_asked_without_end(self):
        self.assertEqual([self.c.may_ask() for _ in range(22)], [True] * 20 + [False] * 2)
        self.assertTrue(any("Hey Jarvis" in m for m in self.box.messages()))

    def test_early_asks_have_their_own_allowance(self):
        got = [self.c.may_ask_early() for _ in range(22)]
        self.assertEqual(got, [True] * 20 + [False] * 2)       # 20 a minute, silently
        self.assertEqual([self.c.may_ask() for _ in range(21)], [True] * 20 + [False])

    def test_early_asks_are_300_a_session(self):
        self.assertEqual((control_live.EARLY_A_MINUTE, control_live.EARLY_ASKS), (20, 300))
        self.c._early_all = control_live.EARLY_ASKS
        self.assertFalse(self.c.may_ask_early())
        self.assertFalse(self.c.may_ask_early(True))

    def test_hey_jarvis_early_asks_count_against_the_allowance(self):
        ahead = control_live._Ahead(self.app, True)
        got = [ahead._allowed("x") for _ in range(22)]
        self.assertEqual(got, [True] * 20 + [False] * 2)
        self.assertFalse(control_live._Ahead(self.app, False)._allowed("x"))   # one pool

    def test_the_months_rs_60_stops_early_starts_without_a_wake_word_only(self):
        from jarvis import spend
        usd = 60.0 / spend.USD_TO_INR
        self.assertTrue(self.c.may_ask_early())
        self.c.month.add(usd)                                  # the month's Claude calls so far
        self.assertFalse(self.c.may_ask_early())               # no early start ...
        self.assertTrue(self.c.may_ask_early(True))            # ... after "Hey Jarvis" still on
        self.assertTrue(self.c.may_ask())                      # and commands still run

    def test_every_no_wake_call_adds_to_the_month_used_or_not(self):
        from jarvis import early, spend
        p = early.Prep("open x", None)
        p.out, p.usd = ("ignore", {}), 0.002
        ahead = control_live._Ahead(self.app, False)
        before = self.c.month.usd()
        ahead._booked(p)
        self.assertAlmostEqual(self.c.month.usd() - before, 0.002)
        self.c.called_without_wake()                           # a call that waited for its price
        self.assertAlmostEqual(self.c.month.usd() - before,
                               0.002 + control_live.NOWAKE_CALL_RS / spend.USD_TO_INR)
        control_live._Ahead(self.app, True)._booked(p)         # "Hey Jarvis": not counted
        self.assertAlmostEqual(self.c.month.usd() - before,
                               0.002 + control_live.NOWAKE_CALL_RS / spend.USD_TO_INR)

    def test_a_used_early_answer_counts_against_the_asks_even_ignore(self):
        for out in (("open_app", {}), ("ignore", {})):
            self.c._asks.clear()
            self.c._asks_all = 0
            early = SimpleNamespace(take=lambda *a, out=out: out)
            got = self.app._ask_brain("open x", {"early": early, "no_wake": True}, None, None,
                                      {}, time.monotonic())
            self.assertEqual(got, out)
            self.assertEqual((len(self.c._asks), self.c._asks_all), (1, 1))
        for _ in range(25):
            self.c.used_early()                                # never refused: it is paid for
        self.assertFalse(self.c.may_ask())

    def test_misheard_live_text_still_gets_a_closed_ahead_for_agreeing_hearings(self):
        seen = []
        real = listener.Listener._finish

        def spy(view, *a, **k):
            seen.append(k.get("early"))
            return real(view, *a, **k)
        with mock.patch.object(listener.Listener, "_finish", spy):
            self.say("open the downloads folder", live="clothes calculator")
        self.assertTrue(seen and seen[0] is not None, seen)
        self.assertTrue(seen[0]._closed)                       # it asks nothing itself
        self.assertTrue(seen[0].enough("Open the downloads folder.", "open the downloads folder"))
        self.assertFalse(seen[0].enough("open the downloads folder", "open the download folder"))

    def test_a_bare_exit_waits_for_more(self):
        self.assertEqual(control_live._more_s("Exit."), control_live.BARE_EXIT_S)
        self.assertEqual(control_live._more_s("exit control mode"), 0.0)

    def test_a_task_ending_forgets_the_screen(self):
        self.app._ctx, self.c._ctx_at = {"text": "In front: Brave"}, 5.0
        t = control_live.cm.Task(id=1, words="open notepad", gen=1)
        with mock.patch.object(self.app, "handle"):
            self.c._work(t)
        self.assertIsNone(self.app._ctx)

    def test_an_error_while_leaving_still_leaves(self):
        with mock.patch.object(self.c, "_do", side_effect=RuntimeError), \
                mock.patch.object(self.c, "_tidy", side_effect=RuntimeError):
            self.c.end()
        self.assertIsNone(self.app.control)
        self.assertIsNone(self.lis.control)

    def test_what_a_rule_answers_asks_nobody(self):
        ahead = control_live._Ahead(self.app, False)
        with mock.patch("jarvis.extras.match", return_value=("clock", {})), \
                mock.patch.object(self.app, "_extras_on", lambda: True):
            self.assertEqual(ahead._lane("what time is it", "what time is it")[0], "local")

    def test_a_noisy_live_text_does_not_waste_the_answer(self):
        # Without ElevenLabs: the last hearing will most likely agree with Whisper's.
        ahead = control_live._Ahead(self.app, False)
        self.assertEqual(ahead._hearings({"round": 0}, "Open the downloads folder.",
                                         "OPEN THE DOWN LOW", None)[2], None)

    def test_two_hearings_that_agree_are_enough(self):
        enough = control_live._Ahead(self.app, False).enough
        self.assertTrue(enough("Close the downloads folder.", "close the downloads folder"))
        self.assertTrue(enough("What time is it?", "What time is it"))
        for a, b in (("Close the downloads folder.", "close the download folder"),  # differ
                     ("So he told me about it.", "so he told me about it"),          # no request
                     ("Play side mode.", "play side mode"),                         # a name
                     ("Search for hunger games.", "search for hunger games"),
                     ("Open the", "open the"), ("", "")):
            self.assertFalse(enough(a, b), a)
        self.assertFalse(control_live.early.Early(self.app, None).enough(
            "What time is it?", "what time is it"))      # only in control mode

    def test_room_talk_asks_nobody(self):
        self.say("so he told me about it")
        self.assertEqual((self.prepared, self.brain_calls), ([], []))

    def test_an_answer_goes_beside_the_task(self):
        self.answers["what day is it"] = ("answer", {"text": "Tuesday."})
        self.tools.held.add("open the first folder")
        self.say("open the first folder")
        self.assertTrue(self.tools.entered.wait(WAIT))
        self.say("what day is it")
        self.until(lambda: any("Tuesday" in m for m in self.box.messages()), "the answer")
        self.assertIsNotNone(self.c.running)              # the first one still runs
        self.assertFalse(self.c.running.dropped)
        self.assertEqual(self.c.session.waiting, [])

    def test_what_needs_the_window_is_decided_again(self):
        self.answers["close this tab"] = ("window", {"action": "one"})
        self.tools.held.add("open the first folder")
        self.say("open the first folder")
        self.assertTrue(self.tools.entered.wait(WAIT))
        self.say("close this tab")
        self.until(lambda: any("tab" in w for w, _ in self.prepared))
        self.answers["close this tab"] = ("window", {"action": "two"})
        self.tools.release.set()
        self.did("open the first folder", "two")

    def test_a_request_dropped_from_the_queue_is_booked(self):
        self.tools.held.add("open the first folder")
        self.say("open the first folder")
        self.assertTrue(self.tools.entered.wait(WAIT))
        self.say("open the second folder")
        self.until(lambda: any("second" in w for w, _ in self.prepared))
        self.say("cancel everything")
        self.until(lambda: False in self.booked, "the thrown away answer")


class HideTest(unittest.TestCase):
    def test_every_text_is_hidden_and_numbers_stay(self):
        import numpy as np
        f = control_live._Hide()

        def line(msg, *args, exc=None):
            r = logging.LogRecord("jarvis", 20, "x", 1, msg, args, exc)
            f.filter(r)
            f.filter(r)
            return logging.Formatter().format(r)
        self.assertEqual(line("heard %r in %.2f s", "secret words", 1.5),
                         "heard '[hidden]' in 1.50 s")
        self.assertEqual(line("%.1f", np.float32(2.0)), "2.0")
        self.assertNotIn("secret", line("%.1f of %s", "secret", ["secret"]))
        self.assertNotIn("secret", line("%(a)s", {"a": "secret"}))
        try:
            raise ValueError("secret words")
        except ValueError:
            import sys
            out = line("failed", exc=sys.exc_info())
        self.assertIn("ValueError", out)
        self.assertNotIn("secret words", out.replace('raise ValueError("secret words")', ""))


if __name__ == "__main__":
    unittest.main()
