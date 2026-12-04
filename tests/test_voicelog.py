"""The voice log (design note: collect every command's audio with what it
was heard as, to improve the hearing later). Temp folders only: never data/voice_log."""
import json
import tempfile
import unittest
import wave
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener, voicelog


def tone(seconds=1.0, amp=0.3):
    t = np.arange(int(16000 * seconds)) / 16000
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


class VoiceLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now = [1_800_000_000.0]
        self.vl = voicelog.VoiceLog(self.dir, clock=lambda: self.now[0], sync=True)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        return [json.loads(l) for l in (self.dir / "index.jsonl").read_text("utf-8").splitlines()]

    def test_keeps_audio_hearings_and_the_retry_before_it(self):
        a = self.vl.new_id()
        self.vl.save(a, tone(), {"heard": "Open things school on YouTube."},
                     raw=tone(amp=0.5), wake=tone(2.0))
        self.now[0] += 13
        b = self.vl.new_id()
        self.vl.save(b, tone(), {"heard": "Change the search to Think School."})
        self.now[0] += 60
        c = self.vl.new_id()
        self.vl.save(c, tone(), {"heard": "Pause the video."})
        day = self.dir / a[:8]
        self.assertTrue((day / f"{a}.wav").exists())
        self.assertTrue((day / f"{a}_raw.wav").exists())
        self.assertTrue((day / f"{a}_wake.wav").exists())
        self.assertFalse((day / f"{b}_raw.wav").exists())     # no echo cancelling then
        with wave.open(str(day / f"{a}.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (16000, 16000))
        r = self.rows()
        self.assertEqual([x["id"] for x in r], [a, b, c])
        self.assertEqual([x["after"] for x in r], [None, a, None])  # 13 s: a retry; 60 s: not
        self.assertTrue(r[0]["echo_cancelled"])
        self.assertEqual(r[0]["heard"], "Open things school on YouTube.")
        self.assertEqual(len({a, b, c}), 3)

    def test_oldest_day_goes_when_over_the_limit(self):
        vl = voicelog.VoiceLog(self.dir, max_mb=0.05, clock=lambda: self.now[0], sync=True)
        (self.dir / "labelled").mkdir()                  # his own folder: never touched
        (self.dir / "labelled" / "mine.wav").write_bytes(b"x" * 200_000)
        with mock.patch.object(voicelog, "TRIM_EVERY", 1):
            first = vl.new_id()
            vl.save(first, tone(1.0), {"heard": "one"})
            self.now[0] += 86400
            second = vl.new_id()
            vl.save(second, tone(1.0), {"heard": "two"})
        self.assertFalse((self.dir / first[:8]).exists())
        self.assertTrue((self.dir / second[:8] / f"{second}.wav").exists())
        self.assertTrue((self.dir / "labelled" / "mine.wav").exists())


class ListenerKeepsItTest(unittest.TestCase):
    def make(self, text="Open things school on YouTube.", ok=True):
        lis = listener.Listener.__new__(listener.Listener)
        lis.overlay = mock.Mock()
        stream = SimpleNamespace(accept_waveform=lambda r, a: None,
                                 result=SimpleNamespace(text=text))
        lis.final = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda s: None)
        lis.voice = SimpleNamespace(score_cmd=lambda a: 0.5, accept=lambda *a: (ok, 1.0),
                                    probably_owner=lambda v: False)
        lis._wake_voice, lis._wake_s, lis._pause_only, lis._follow = 0.7, 1.0, False, False
        lis._wake_meta = {"stock": 0.4, "personal": 0.99, "voice": 0.7, "echo": "voice",
                          "strong": True, "unsure": False}
        lis._wake_clip = tone(2.0)
        lis._running, lis._ring = False, deque()
        lis._reset_wake = lambda: None
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        lis.voicelog = voicelog.VoiceLog(Path(self.tmp.name), sync=True)
        return lis

    def rows(self):
        f = Path(self.tmp.name) / "index.jsonl"
        return [json.loads(l) for l in f.read_text("utf-8").splitlines()] if f.exists() else []

    def test_a_command_is_kept_and_linked_to_the_command_log(self):
        lis = self.make()
        handled = []
        app = SimpleNamespace(whisper=None, follow_up=None,
                              handle=lambda text, meta: handled.append((text, meta)))
        lis._finish(tone(), "open things", app, "Open things cool on YouTube.", raw=tone(amp=0.6))
        self.assertEqual(len(handled), 1)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(handled[0][1]["audio"], rows[0]["id"])
        self.assertEqual(rows[0]["heard"], "Open things school on YouTube.")
        self.assertEqual(rows[0]["streaming"], "Open things cool on YouTube.")
        self.assertIsNone(rows[0]["dropped"])
        self.assertTrue(rows[0]["echo_cancelled"])
        self.assertEqual(rows[0]["wake"]["personal"], 0.99)
        day = Path(self.tmp.name) / rows[0]["id"][:8]
        self.assertEqual(len(list(day.glob("*.wav"))), 3)
        # The mic before echo cancelling is louder (the video): scaled on its own, never
        # clipped (review 2026-11-18).
        with wave.open(str(day / f"{rows[0]['id']}_raw.wav")) as w:
            peak = np.abs(np.frombuffer(w.readframes(w.getnframes()), np.int16)).max()
        self.assertLess(peak, 32000)

    def test_dropped_commands_are_kept_too(self):
        lis = self.make(ok=False)
        app = SimpleNamespace(whisper=None, follow_up=None, handle=mock.Mock(),
                              wake_ended=lambda said_nothing: None)
        lis._finish(tone(), "", app)
        app.handle.assert_not_called()
        self.assertEqual(self.rows()[0]["dropped"], "voice check")

    def test_listening_keeps_the_mic_from_before_echo_cancelling(self):
        lis = self.make()
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: None)
        lis.vad = SimpleNamespace(accept_waveform=lambda x: None, is_speech_detected=lambda: True,
                                  empty=lambda: True)
        lis.online = SimpleNamespace(is_ready=lambda s: False, get_result=lambda s: "")
        lis._stream = SimpleNamespace(accept_waveform=lambda r, x: None)
        lis._no_box, lis._unsure, lis.stop_word = True, False, "terminate"
        lis._partial, lis._speech_at, lis._quiet_since, lis._t0 = "", None, None, 1e18
        lis.stt = {"no_speech_timeout": 5, "max_command": 15}
        lis._audio, lis._raw_audio, lis._aec_used = [], [], False
        cleaned, raw = np.zeros(1280, np.float32), np.ones(1280, np.float32)
        lis._raw_block = None                        # PC silent: the canceller didn't run
        lis._listen_step(cleaned, app=None)
        lis._raw_block = raw                         # it ran on this block
        lis._listen_step(cleaned, app=None)
        self.assertTrue(lis._aec_used)
        self.assertIs(lis._raw_audio[0], cleaned)    # same as heard when it didn't run
        self.assertIs(lis._raw_audio[1], raw)

    def test_off_by_default(self):
        lis = listener.Listener.__new__(listener.Listener)
        self.assertIsNone(lis.voicelog)


if __name__ == "__main__":
    unittest.main()
