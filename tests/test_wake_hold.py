"""An unsure wake's audio waits for its check before anything goes to Scribe (design note: "start the savings thing"; false wakes over music streamed to Scribe were
about Rs 3.4 a day on 19 Nov). A false wake then sends nothing and is billed nothing; a
real one sends everything from the start of speech at the check's yes. Fake Scribe
server, fake hearings: no network, mic or real Whisper."""
import threading
import unittest

import numpy as np

from jarvis import scribe
from test_scribe_live import REPLY, WAIT, ListenerBase, block


class HeldWake(ListenerBase):
    def unsure_wake(self):
        """A wake only his trained model was sure of: its check (Whisper + Scribe on the
        wake clip) is ours to answer."""
        lis = self.lis
        lis._unsure, lis._soft = True, False
        lis._wake_meta = dict(lis._wake_meta, unsure=True)
        done, box = threading.Event(), {"left": 2}
        lis._check_wake = lambda: setattr(lis, "_wake_check", (done, box))
        self.wake()
        self.assertTrue(lis._box_held)
        return done, box

    def spoken(self):
        return np.concatenate(self.lis._audio)[self.lis._speech_at:]

    def test_a_false_wake_sends_and_bills_nothing(self):
        lis = self.make()
        done, box = self.unsure_wake()
        live = lis._live
        self.speak()
        self.assertFalse(lis._live_fed)                  # held while the check runs
        box.update(whisper="It's another box.", scribe="Another box.")
        done.set()
        lis._step(block(0.3), self.app)                  # the gate drops it
        self.assertEqual(lis.state, "idle")
        self.assertTrue(live.cancelled)
        self.assertEqual(live.seconds, 0)
        live._thread.join(WAIT)
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.handled, [])

    def test_a_yes_while_he_talks_sends_everything_from_the_start(self):
        lis = self.make()
        done, box = self.unsure_wake()
        self.speak(loud=3)
        self.assertFalse(lis._live_fed)
        box["ok"] = "scribe: Hey, Jarvis."
        done.set()
        self.speak(quiet=0, loud=3)
        self.assertTrue(lis._live_fed)
        self.end()
        audio = self.spoken()                            # the last (quiet) block included
        text, meta = self.handled[0]
        self.assertEqual(text, REPLY)                    # Scribe's hearing, as on any wake
        self.assertFalse(meta.get("unsure"))
        self.assertEqual(self.server.sockets[0].audio(), scribe.pcm16(audio))

    def test_words_end_first_then_a_yes_sends_the_held_audio(self):
        lis = self.make()
        done, box = self.unsure_wake()
        live = lis._live
        self.speak()
        threading.Timer(0.2, lambda: (box.update(ok="scribe: Jarvis."), done.set())).start()
        self.end()
        audio = self.spoken()
        text, _meta = self.handled[0]
        self.assertEqual(text, REPLY)
        self.assertEqual(self.server.sockets[0].audio(), scribe.pcm16(audio))
        live._thread.join(WAIT)
        (line,) = self.ledger()
        self.assertAlmostEqual(line["units"]["seconds"], len(audio) / 16000, places=2)

    def test_words_end_first_then_a_no_sends_nothing(self):
        lis = self.make()
        done, box = self.unsure_wake()
        live = lis._live
        self.speak()
        threading.Timer(0.2, lambda: (box.update(whisper="Hey guys.", scribe="Hey guys."),
                                      box.update(left=0), done.set())).start()
        self.end()
        self.assertEqual(self.handled, [])               # dropped: no "Hey Jarvis"
        self.assertTrue(live.wait(WAIT))
        self.assertEqual(live.seconds, 0)
        live._thread.join(WAIT)
        self.assertEqual(self.ledger(), [])

    def test_a_check_that_failed_streams_as_before(self):
        lis = self.make()
        done, box = self.unsure_wake()
        box.update(whisper_error="ConnectionError", scribe_error="ConnectionError", left=0)
        done.set()
        self.speak()
        self.assertTrue(lis._live_fed)                   # nothing to wait for: not held

    def test_a_sure_wake_streams_at_once(self):
        lis = self.make()
        self.wake()
        self.speak(loud=2)
        self.assertTrue(lis._live_fed)


if __name__ == "__main__":
    unittest.main()
