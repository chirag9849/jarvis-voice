"""A held line always ends (22 Dec 2026): "play Stay With Me", "remind me at 7", "set an alarm
at 5" end in a word that looks unfinished. They wait for a mid-sentence pause, but after the
pause they run, and are never dropped. Same fakes as test_control_live.

Any line of 3+ words is never hidden: it runs, or is sent to Claude to be asked about, after
its wait. Only 1 to 2 cut-off words ("open the") may still be dropped.

Known gaps (2026-12-22), not fixed, can wait:
- "type falcon" then a pause, in the password box.
- "write neatly in your notebook" is typed as text.
- "close the budget file" for a file whose title differs.
"""
import time
import unittest
from unittest import mock

from jarvis import control_live
from test_control_live import Base, block


class HeldTest(Base):
    def setUp(self):
        super().setUp()
        self.open_mode()

    def test_they_run_after_the_pause(self):
        for line in ("play Stay With Me", "remind me at 7", "set an alarm at 5", "call me",
                     "text me at 6"):
            self.assertTrue(control_live.unfinished(line), line)
            self.tools.did.clear()
            self.say(line, wake=True)
            self.until(lambda: self.tools.did, line)
            self.idle()

    def test_a_pause_inside_a_sentence_still_waits(self):
        c = self.app.control
        self.say("open the", wake=True)
        time.sleep(0.1)
        c.session.tick(time.monotonic() + 0.0)
        self.assertEqual(self.tools.did, [])
        self.say("downloads folder")
        self.until(lambda: self.tools.did, "joined")


PLAIN = (
    "print this document", "wake me up at 6", "print this", "next song", "open notepad",
    "open the downloads folder", "play Stay With Me", "remind me at 7", "set an alarm at 5",
    "text me at 6", "turn the volume down", "mute the sound", "take a screenshot",
    "close the window", "lock the screen", "show me the desktop", "go to the settings",
    "scroll down a bit", "type hello world", "set a timer for 5 minutes",
    "what is the weather", "what time is it", "open calculator", "play some music",
    "pause the music", "search for cheap flights", "open chrome", "close notepad",
    "skip this song", "play the next song", "increase the volume", "open file explorer",
    "save this document", "download the latest report", "remind me to call Asha tomorrow",
    "wake me up at 7 tomorrow", "print the first page", "schedule a meeting at 5",
    "open my downloads folder", "show me my calendar", "switch to the browser",
    "minimize all windows",
    "quit Paint", "translate this page to English", "bring Chrome to the front",
    "duplicate the window", "maximize the window", "close Calculator", "open Paint",
    "go back", "refresh the page", "zoom in", "open a new tab", "switch to Chrome",
    "snap the window to the left",
    # They end in a joining word: they wait, then run or are asked about, never dropped
    "I want to go to", "look up cheap flights to", "open the browser and", "play some music for",
    "wake me up with", "remind me to call the", "set an alarm at",
)


class NeverDroppedTest(Base):
    def setUp(self):
        super().setUp()
        for name in ("ASKS_A_MINUTE", "ASKS"):      # the bill guard (it says so aloud) is not under test
            p = mock.patch.object(control_live, name, 1000)
            p.start()
            self.addCleanup(p.stop)
        self.open_mode()

    def test_forty_plain_commands_run_or_are_asked_about(self):
        self.assertGreaterEqual(len(PLAIN), 40)
        lost = []
        for line in PLAIN:
            self.tools.did.clear()
            self.brain_calls.clear()
            self.say(line)
            end = time.monotonic() + 4
            while time.monotonic() < end and not (self.tools.did or self.brain_calls):
                time.sleep(0.02)
                self.lis._step(block(), self.app)
            if not (self.tools.did or self.brain_calls):
                lost.append(line)
            self.idle()
        self.assertEqual(lost, [], "dropped silently")


class StartFailsTest(Base):
    def test_a_failure_halfway_leaves_nothing_on(self):
        from jarvis import passwords
        self.app._flash = lambda *a, **k: None
        with mock.patch.object(control_live.ControlLive, "_hold_hindi",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                control_live.ControlLive(self.app, self.lis).start()
        self.assertFalse(passwords.CONTROL_ON)
        self.assertIsNone(self.app.control)
        self.assertIsNone(self.lis.control)

