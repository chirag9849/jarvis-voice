"""Whisper on the GPU as the main hearing, Parakeet second (2026-11-17: 26% vs 52% word
errors on the owner's commands through the webcam mic)."""
import unittest
from unittest import mock

import numpy as np

from jarvis import listener, whisper


class PickHearingTest(unittest.TestCase):
    pick = staticmethod(listener.Listener._pick_hearing)

    def test_whisper_first_parakeet_second(self):
        self.assertEqual(self.pick("Open WhatsApp.", "Hope it works.", "Open What"),
                         ("Open WhatsApp.", "Hope it works."))

    def test_made_up_whisper_falls_back_to_parakeet(self):
        for made_up in ("Thank you.", "Thank you, sir.", "Thanks for watching!", "you", ""):
            text, second = self.pick(made_up, "Play Kesariya by Arijit", "Play Kes")
            self.assertEqual(text, "Play Kesariya by Arijit", made_up)

    def test_no_whisper_is_the_old_behaviour(self):
        self.assertEqual(self.pick("", "Play Netflix.", "Play Net"),
                         ("Play Netflix.", "Play Net"))
        self.assertEqual(self.pick("", "", "Play Net"), ("Play Net", ""))

    def test_made_up_text_alone_is_never_the_command(self):
        # "Bye." made up by Whisper with nothing from Parakeet could turn Jarvis off.
        self.assertEqual(self.pick("Bye.", "", ""), ("", ""))
        self.assertEqual(self.pick("Thank you, sir.", "", "Play"), ("Play", ""))

    def test_real_short_words_are_not_called_made_up(self):
        for real in ("Pause.", "Thank you Jarvis, play it", "Play some music",
                     "Okay play Netflix"):
            self.assertFalse(whisper.looks_made_up(real), real)


class WhisperProcessTest(unittest.TestCase):
    def test_missing_install_is_a_clear_error(self):
        w = whisper.Whisper({"exe": "runtime/nope/whisper-server.exe",
                             "model": "models/nope.bin"})
        with self.assertRaises(RuntimeError):
            w.start()
        self.assertFalse(w.ready)

    def test_wav_is_16k_mono(self):
        import io
        import wave
        data = whisper._wav(np.zeros(16000, np.float32))
        with wave.open(io.BytesIO(data)) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()),
                             (1, 16000, 16000))


if __name__ == "__main__":
    unittest.main()
