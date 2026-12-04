"""Wispr Flow dictation by voice (design note). Fake Wispr, fake keys, fake
clipboard, fake clock: no real key is pressed and the real clipboard is never touched."""
import threading
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import brain, wispr

PTT, COPY, ESC = tuple(wispr.DEFAULTS["ptt"]), tuple(wispr.DEFAULTS["copy_last_text"]), (0x1B,)


class FakeWorld:
    """Wispr Flow + the owner + the clipboard, on a fake clock."""
    def __init__(self, talk_s=5.0, starts=True, he_stops_at=None, pastes=True):
        self.pastes = pastes                       # False: Wispr never pastes (clipboard same)
        self.t = 100.0
        self.talk_until = None
        self.talk_s, self.starts, self.he_stops_at = talk_s, starts, he_stops_at
        self.recording = False
        self.ptt_presses = 0
        self.keys = []
        self.seq, self.clip = 1, "old clipboard"
        self.watching = []
        world = self

        class Listener:
            last_speech_at = 0.0
            pc_sound = SimpleNamespace(
                mic_taken=lambda: "Wispr Flow" if world.recording else None)

            def speech_watch(self, on):
                world.watching.append(on)
                self.last_speech_at = 0.0
                if on and world.talk_s:
                    world.talk_until = world.t + world.talk_s
        self.listener = Listener()

    # the clock
    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s
        if self.talk_until and self.t <= self.talk_until:
            self.listener.last_speech_at = self.t
        if self.he_stops_at and self.recording and self.t >= self.he_stops_at:
            self.recording = False
            self.seq += 1                         # Wispr pastes it

    # the keys
    def press(self, keys):
        keys = tuple(keys)
        self.keys.append(keys)
        if keys == PTT:
            self.ptt_presses += 1
            if self.ptt_presses == 2 and self.starts:
                self.recording = True
            elif self.ptt_presses == 3 and self.recording:
                self.recording = False
                self.seq += 1 if self.pastes else 0   # Wispr pastes through the clipboard
        elif keys == COPY:
            self.seq += 1
            self.clip = "Remind me to call the bank tomorrow at ten."
        elif keys == ESC:
            self.recording = False

    # where the text went, and Wispr's history (never the real ones)
    target = {"hwnd": 7, "exe": "notepad.exe", "url": "", "focus": None}
    history = None                                 # None: unreadable, "" none yet, or text

    def run(self, cancel=None):
        self.clip_set = []
        with mock.patch.object(wispr, "time", self), \
                mock.patch.object(wispr, "_press", side_effect=self.press), \
                mock.patch.object(wispr, "running", return_value=True), \
                mock.patch.object(wispr, "bindings", return_value=dict(wispr.DEFAULTS)), \
                mock.patch.object(wispr, "clipboard_seq", side_effect=lambda: self.seq), \
                mock.patch.object(wispr, "clipboard_text", side_effect=lambda: self.clip), \
                mock.patch.object(wispr, "set_clipboard",
                                  side_effect=lambda t: self.clip_set.append(t) or True), \
                mock.patch.object(wispr, "history_text", side_effect=lambda since: self.history), \
                mock.patch.object(wispr, "front_target", side_effect=lambda: dict(self.target)):
            return wispr.dictate(self.listener, cancel)


class DictateTest(unittest.TestCase):
    def test_talk_then_quiet_stops_and_copies(self):
        w = FakeWorld(talk_s=5.0)
        out = w.run()
        self.assertEqual(w.keys, [PTT, PTT, PTT, COPY])    # double = hands-free, once = stop
        self.assertIn("Copied to your clipboard", out)
        self.assertIn("call the bank", out)
        self.assertEqual(w.watching, [True, False])         # the mic watch ends
        self.assertFalse(w.recording)

    def test_it_waits_for_the_pause_not_the_first_breath(self):
        w = FakeWorld(talk_s=30.0)
        w.run()
        self.assertGreater(w.t - 100.0, 30.0 + wispr.SILENCE_S - 0.5)

    def test_wispr_didnt_start(self):
        w = FakeWorld(starts=False)
        out = w.run()
        self.assertIn("didn't start recording", out)
        self.assertEqual(w.keys, [PTT, PTT])

    def test_nothing_said_cancels_with_wisprs_own_key(self):
        w = FakeWorld(talk_s=0)
        out = w.run()
        self.assertEqual(w.keys[-1], ESC)
        self.assertIn("didn't hear anything", out)
        self.assertNotIn(COPY, w.keys)

    def test_terminate_cancels(self):
        w = FakeWorld(talk_s=60.0)
        cancel = threading.Event()
        cancel.set()
        out = w.run(cancel)
        self.assertEqual(out, "Cancelled the dictation.")
        self.assertEqual(w.keys[-1], ESC)

    def test_he_stops_it_himself(self):
        w = FakeWorld(talk_s=4.0, he_stops_at=103.0)
        out = w.run()
        self.assertEqual(w.keys, [PTT, PTT, COPY])          # no extra stop press
        self.assertIn("Copied", out)

    def test_no_listener(self):
        self.assertIn("can't hear the mic", wispr.dictate(None))

    def test_his_bindings_are_read_from_wisprs_config(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"prefs": {"user": {"shortcuts": {
                "164+81": "ptt", "160+164+88": "copy_last_text", "27": "dismiss"}}}}))
            with mock.patch.object(wispr, "CONFIG", f):
                keys = wispr.bindings()
        self.assertEqual(keys["ptt"], [164, 81])
        self.assertEqual(keys["copy_last_text"], [160, 164, 88])


SAID = "Did you get a chance to see this?"
WA = {"hwnd": 42, "exe": "brave.exe", "url": "web.whatsapp.com",
      "focus": {"type": "EditControl", "name": "Type a message", "aid": "", "cls": "",
                "password": False, "hwnd": 42}}


def at(target, **focus):
    return dict(target, focus=dict(target["focus"], **focus))


class HistoryAndSendTest(unittest.TestCase):
    """2026-11-20 11:15: Shift+Alt+X (Wispr's copy key) is also a Brave tab shortcut and
    switched his tab; the text now comes from Wispr's history, and a dictation into a
    chat's message box is offered for sending ("allowed, allowed")."""

    def world(self, target=None, history=SAID, **kw):
        w = FakeWorld(talk_s=4.0, **kw)
        w.history = history
        if target is not None:
            w.target = target
        return w

    def test_text_comes_from_wisprs_history_without_the_copy_key(self):
        w = self.world()
        out = w.run()
        self.assertEqual(w.keys, [PTT, PTT, PTT])           # Shift+Alt+X never pressed
        self.assertIn(SAID, out)
        self.assertEqual(w.clip_set, [SAID])                # still on his clipboard
        self.assertEqual(wispr.LAST["text"], SAID)

    def test_a_browser_in_front_never_gets_the_copy_key(self):
        w = self.world(target=dict(WA, url="youtube.com/watch?v=x"), history=None)
        out = w.run()
        self.assertNotIn(COPY, w.keys)
        self.assertIn("couldn't read the text back", out)

    def test_history_unreadable_does_not_wait(self):
        w = self.world(history=None)
        w.run()
        self.assertIn(COPY, w.keys)                         # not a browser: the old way
        self.assertLess(w.t - 100.0, 4.0 + wispr.SILENCE_S + wispr.HISTORY_WAIT_S)

    def test_chat_message_box_asks_to_send(self):
        from jarvis.tools import Confirm
        w = self.world(target=WA)
        out = w.run()
        self.assertIsInstance(out, Confirm)
        self.assertIn("WhatsApp", out.question)
        self.assertIn(SAID, out.question)
        self.assertNotIn((wispr.VK_RETURN,), w.keys)        # nothing sent before the OK

    def test_no_ask_when_it_may_not_be_in_the_box(self):
        for target in (at(WA, name="Search input textbox"),            # search box
                       at(WA, type="ButtonControl"),                    # not a text box
                       at(WA, password=True),
                       at(WA, hwnd=5),                                  # another window
                       dict(WA, url="youtube.com/watch?v=x"),           # not a chat
                       at(dict(WA, url="instagram.com/direct/t/1"), name="Add a comment")):
            out = self.world(target=target).run()
            self.assertIsInstance(out, str, target)
        out = self.world(target=WA, pastes=False).run()                 # never pasted
        self.assertIsInstance(out, str)

    def test_email_is_never_offered_for_sending(self):
        mail = at(dict(WA, url="mail.google.com/mail/u/0/#inbox?compose=new"),
                  name="Message Body")
        out = self.world(target=mail).run()
        self.assertIsInstance(out, str)
        self.assertIn("You press Send", out)

    def test_chat_apps_and_sites(self):
        self.assertEqual(wispr.chat_app({"exe": "whatsapp.root.exe"}), "WhatsApp")
        self.assertEqual(wispr.chat_app({"exe": "chrome.exe", "url": "https://chatgpt.com/c/1"}),
                         "ChatGPT")
        self.assertEqual(wispr.chat_app({"exe": "brave.exe", "url": "www.instagram.com/direct/t/9"}),
                         "Instagram")
        self.assertIsNone(wispr.chat_app({"exe": "brave.exe", "url": "instagram.com/reels/1"}))
        self.assertIsNone(wispr.chat_app({"exe": "brave.exe", "url": "notwhatsapp.com"}))
        self.assertIsNone(wispr.chat_app({"exe": "notepad.exe"}))
        self.assertTrue(wispr.is_mail({"exe": "brave.exe", "url": "outlook.office.com/mail/"}))


class SendDictatedTest(unittest.TestCase):
    def send(self, now):
        pressed = []
        with mock.patch.object(wispr, "_press", side_effect=lambda k: pressed.append(tuple(k))):
            out = wispr.send_dictated(WA, SAID, "WhatsApp", now=lambda: now)
        return out, pressed

    def test_one_enter_in_the_same_box(self):
        out, pressed = self.send(dict(WA))
        self.assertEqual(pressed, [(wispr.VK_RETURN,)])
        self.assertIn("Sent in WhatsApp", out)
        self.assertIn(SAID, out)

    def test_nothing_pressed_when_things_moved(self):
        for now in (at(dict(WA, hwnd=99), hwnd=99),            # another window in front
                    dict(WA, url="youtube.com/watch?v=1"),     # the tab changed
                    at(WA, name="Search input textbox"),       # cursor in the search box
                    dict(WA, focus=None)):                     # focus unknown
            out, pressed = self.send(now)
            self.assertEqual(pressed, [], now)
            self.assertIn("didn't send", out)
            self.assertIn("still there", out)

    def test_the_same_words_again_are_sent_again(self):
        self.send(dict(WA))
        out, pressed = self.send(dict(WA))                    # rule 49
        self.assertEqual(pressed, [(wispr.VK_RETURN,)])

    def test_the_confirm_sends_through_send_dictated(self):
        w = HistoryAndSendTest().world(target=WA)
        confirm = w.run()
        pressed = []
        with mock.patch.object(wispr, "_press", side_effect=lambda k: pressed.append(tuple(k))), \
                mock.patch.object(wispr, "front_target", return_value=dict(WA)):
            out = confirm.resume()
        self.assertEqual(pressed, [(wispr.VK_RETURN,)])
        self.assertIn("Sent", out)


class HistoryReadTest(unittest.TestCase):
    """Wispr's History table in a temp file: never his real database."""

    def test_newest_row_after_the_start_and_not_dismissed(self):
        import sqlite3
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "flow.sqlite"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE History (timestamp DATETIME, status TEXT, pastedText "
                        "TEXT, editedText TEXT, formattedText TEXT, asrText TEXT)")
            rows = [("2026-11-20 05:40:00.000 +00:00", "formatted", "old one ", "", "", ""),
                    ("2026-11-20 05:44:04.955 +00:00", "formatted", SAID + " ", "", SAID, ""),
                    ("2026-11-20 05:44:09.000 +00:00", "dismissed", "cancelled", "", "", "")]
            con.executemany("INSERT INTO History VALUES (?, ?, ?, ?, ?, ?)", rows)
            con.commit()
            con.close()
            since = datetime(2026, 11, 20, 5, 44, 1, tzinfo=timezone.utc)
            self.assertEqual(wispr.history_text(since, db), SAID)
            later = datetime(2026, 11, 20, 5, 50, tzinfo=timezone.utc)
            self.assertEqual(wispr.history_text(later, db), "")
            self.assertIsNone(wispr.history_text(since, Path(d) / "missing" / "x.sqlite"))


class SpeechWatchTest(unittest.TestCase):
    def test_idle_frames_mark_speech_only_while_watching(self):
        from jarvis.listener import Listener
        lis = Listener.__new__(Listener)
        speech = {"on": True}
        lis.vad = SimpleNamespace(reset=lambda: None, accept_waveform=lambda x: None,
                                  is_speech_detected=lambda: speech["on"],
                                  empty=lambda: True, pop=lambda: None)
        lis._ring = deque(maxlen=4)
        lis.wake = SimpleNamespace(predict=lambda x: {})
        lis.wake_name = "hey_jarvis"
        lis.personal = None
        lis._stock_recent = deque(maxlen=4)
        lis.pc_sound = SimpleNamespace(playing=lambda: False, mic_taken=lambda: "Wispr Flow")
        lis.threshold = 0.5
        lis._last_wake = 0.0
        x = np.zeros(1280, np.float32)
        lis._idle_step(x)
        self.assertEqual(lis.last_speech_at, 0.0)           # not watching: nothing
        lis.speech_watch(True)
        lis._idle_step(x)
        self.assertGreater(lis.last_speech_at, 0.0)
        lis.speech_watch(False)
        self.assertEqual(lis.last_speech_at, 0.0)

    def test_busy_state_too(self):
        # The dictation runs inside app.handle, i.e. while the listener is "busy": the
        # first version only watched in the idle state and would have cancelled every
        # dictation after 15 s of "nothing said".
        from jarvis.listener import Listener
        lis = Listener.__new__(Listener)
        resets = []
        lis.vad = SimpleNamespace(reset=lambda: resets.append(1),
                                  accept_waveform=lambda x: None,
                                  is_speech_detected=lambda: True, empty=lambda: True,
                                  pop=lambda: None)
        lis.stop_model = None
        lis.personal = None
        stream = SimpleNamespace(accept_waveform=lambda rate, x: None)
        lis.online = SimpleNamespace(create_stream=lambda: stream, is_ready=lambda s: False,
                                     get_result=lambda s: "")
        lis._stop_stream = None
        lis._stop_sent = False
        lis.stop_word = "terminate"
        lis.speech_watch(True)
        self.assertEqual(resets, [])                     # not from the app's thread
        lis._busy_step(np.zeros(1280, np.float32), app=None)
        self.assertEqual(resets, [1])                    # on the listener's own thread
        self.assertGreater(lis.last_speech_at, 0.0)


class WisprWordsTest(unittest.TestCase):
    def test_open_wispr_flow_is_dictation(self):
        for said in ("Open Wispr Flow.", "open whisper flow", "Hey Jarvis, open Whisper Flow"):
            self.assertEqual(brain.sanity_check(said, "open_app", {"name": "Wispr Flow"}),
                             ("dictate", {}), said)
        self.assertEqual(brain.sanity_check("let me dictate", "dictate", {}), ("dictate", {}))
        self.assertEqual(brain.sanity_check("open ChatGPT", "open_app", {"name": "ChatGPT"})[0],
                         "open_app")


if __name__ == "__main__":
    unittest.main()
