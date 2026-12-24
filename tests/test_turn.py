"""When he has finished (jarvis.turn, part "smart_end"): a whole player command ends sooner,
half a sentence is waited for longer, all else as before. English, Hindi, Hinglish."""
import unittest
from types import SimpleNamespace

from jarvis import realtime, turn
from jarvis.listener import DANGLING
from test_scribe_live import ListenerBase, block


class WordsTest(unittest.TestCase):
    def test_finished(self):
        for t in ("pause the video", "Pause.", "volume 40", "set the volume to 30",
                  "next song", "pause karo", "Hey can you pause the video?"):
            self.assertTrue(turn.closed(t), t)

    def test_may_go_on(self):
        for t in ("play", "Play.", "resume", "next", "stop", "skip", "play Kesariya",
                  "open Spotify", "set the volume to", "pause the video and", "", None,
                  "don't pause the video", "pause no", "pause the video no wait",
                  "play the video about rain", "message mom", "volume"):
            self.assertFalse(turn.closed(t), t)

    def test_the_cloud_hears_something_else(self):
        self.assertTrue(turn.closed("volume 40", "Volume 40."))
        self.assertTrue(turn.closed("pause the video", "Pause the"))      # only late
        self.assertFalse(turn.closed("pause the video", "Play the"))
        self.assertFalse(turn.closed("volume 40", "Volume 14."))
        self.assertFalse(turn.closed("pause the video", "Pause the video and open"))

    def test_waits_longer_after_half_a_sentence(self):
        for t in ("play Kesariya aur", "set a timer for 20", "Move it to the",
                  "volume 50 no", "gaana chalao aur", "message mom ko", "open the"):
            self.assertGreater(turn.extra(t, DANGLING), 0, t)
        for t in ("open Spotify", "pause the video", "", "play Kesariya"):
            self.assertEqual(turn.extra(t, DANGLING), 0, t)

    def test_not_smart_is_exactly_the_old_rule(self):
        for t in ("play Kesariya aur", "set a timer for 20", "move it to the", "open x", ""):
            last = t.split()[-1] if t else ""
            self.assertEqual(turn.extra(t, DANGLING, smart=False),
                             0.7 if last in DANGLING else 0.0, t)

    def test_change_of_mind(self):
        for t in ("pause, no", "wait pause", "don't pause", "don\u2019t pause", "mat roko",
                  "nahi pause karo", "actually pause"):
            self.assertTrue(turn.unsure_words(t), t)
        self.assertFalse(turn.unsure_words("pause the video"))


class Vad:
    """Says "quiet" `lag` blocks after the sound stops, as the real one does."""

    def __init__(self, lag):
        self.lag, self.n, self.on = lag, 0, False

    def reset(self):
        self.n, self.on = 0, False

    def empty(self):
        return True

    def accept_waveform(self, x):
        if abs(x).max() > 0.1:
            self.on, self.n = True, 0
        elif self.on:
            self.n += 1
            self.on = self.n < self.lag

    def is_speech_detected(self):
        return self.on


class ListenerTest(ListenerBase):
    BLOCK_S = 0.08

    def ends_after(self, words, way, cloud=""):
        """Blocks of silence until he is taken to have finished (a clock of blocks)."""
        import time
        from unittest import mock
        lis = self.make()
        now = [1000.0]
        lis.vad = Vad(6)                         # [stt] min_silence, 0.5 s
        lis._quiet = turn.Quiet(Vad(3), 0.24, clock=lambda: now[0])
        lis.stt = {"no_speech_timeout": 30, "max_command": 30, "min_silence": 0.5}
        with mock.patch.object(realtime, "choose", lambda: way), \
                mock.patch.object(time, "monotonic", lambda: now[0]), \
                mock.patch.object(lis, "_finish"):
            self.wake()
            lis._live = None if not cloud else SimpleNamespace(
                partial=cloud, cancel=lambda *a: None, feed=lambda *a: None)
            lis._feed_live = lambda x: None
            lis._end_live = lambda: None
            lis.online.text = words
            for _ in range(6):
                lis._step(block(0.3), self.app)
                now[0] += self.BLOCK_S
            for k in range(1, 40):
                lis._step(block(0.002), self.app)
                now[0] += self.BLOCK_S
                if lis.state != "listening":
                    return round(k * self.BLOCK_S, 2)
        return None

    def test_a_finished_one_ends_sooner_a_half_one_later(self):
        smart = realtime.Way({"smart_end"})
        usual = self.ends_after("pause the video", realtime.BEFORE)
        self.assertLessEqual(self.ends_after("pause the video", smart), usual - 0.1)
        self.assertEqual(self.ends_after("open spotify", smart), usual)
        self.assertEqual(self.ends_after("play", smart),       # "play": 0.7 s more, as before
                         self.ends_after("play", realtime.BEFORE))
        self.assertEqual(self.ends_after("volume 40", smart, cloud="Volume 14."), usual)
        self.assertGreater(self.ends_after("message mom actually", smart), usual + 0.5)
        self.assertEqual(self.ends_after("message mom actually", realtime.BEFORE), usual)

    def test_whisper_hears_a_command_once_and_the_work_travels_with_it(self):
        from unittest import mock
        import time
        way = realtime.Way({"prepare"})
        lis = self.make()
        self.app._pending = None
        self.app.cfg = {}
        lis.voice.cfg, lis.voice.enrolled = {"enabled": False}, True
        lis._quiet = turn.Quiet(Vad(3))
        heard = []
        self.wh.transcribe = lambda a, *x, **k: "" if k.get("language") else \
            heard.append(len(a)) or "open think school"
        with mock.patch.object(realtime, "choose", lambda: way):
            self.wake()
            self.speak()
            lis.vad.speech = True                # the usual detector still says "speaking"
            for _ in range(4):
                lis._step(block(0.002), self.app)
            for _ in range(200):
                if heard:
                    break
                time.sleep(0.01)
            self.end()
        self.assertEqual(len(heard), 1)
        self.assertIn("early", self.handled[0][1])
        self.assertIs(self.handled[0][1]["way"], way)
        self.assertTrue(self.handled[0][1]["early"]._dropped)

    def test_the_usual_way_loads_no_second_detector(self):
        from unittest import mock
        lis = self.make()
        with mock.patch.object(turn, "make_quiet") as made:
            self.wake()
            self.speak()
            self.end()
        made.assert_not_called()
        self.assertIsNone(lis._quiet)
        self.assertNotIn("early", self.handled[0][1])
        self.assertNotIn("way", self.handled[0][1])

    def test_a_detector_that_wont_load_leaves_the_usual_way(self):
        from unittest import mock
        lis = self.make()
        with mock.patch.object(realtime, "choose", lambda: realtime.Way({"smart_end"})), \
                mock.patch.object(turn, "make_quiet", side_effect=OSError):
            self.wake()
            self.speak()
            self.end()
        self.assertIs(lis._way, realtime.BEFORE)
        self.assertEqual(len(self.handled), 1)


if __name__ == "__main__":
    unittest.main()
