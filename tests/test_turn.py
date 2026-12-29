"""When he has finished (jarvis.turn, part "smart_end"): a whole player command ends sooner,
half a sentence is waited for longer, all else as before. English, Hindi, Hinglish."""
import unittest
from types import SimpleNamespace

from jarvis import realtime, turn
from jarvis.listener import DANGLING
from test_scribe_live import REPLY, ListenerBase, block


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

    def test_only_its_verb_is_no_order_yet(self):
        for t in ("Shift", "now make", "open a new", "or open... Open a new"):
            self.assertEqual(turn.extra(t, DANGLING, smart=False), 0.7, t)
        for t in ("what did they change", "that is the right move", "what's new", "open a new tab", "shift Brave to screen 2"):
            self.assertEqual(turn.extra(t, DANGLING, smart=False), 0, t)

    def test_the_hearing_with_more_words_decides(self):
        for live, cloud, wait in (("change speaker", "Change speaker to", 0.7), ("", "Open", 0.7), ("change speaker to", "Change", 0.7),
                                  ("switch", "Switch themes.", 0), ("open Notepad", "Open", 0), ("open Notepad", None, 0), ("", "Play.", 0),
                                  ("volume set", "What's the volume set to?", 0)):
            self.assertEqual(turn.extra(turn.fuller(live, cloud), DANGLING, smart=False), wait, (live, cloud))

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
            lis._live = SimpleNamespace(partial=cloud or words,     # the live words are Scribe's
                                        cancel=lambda *a: None, feed=lambda *a: None)
            lis._feed_live = lambda x: None
            lis._end_live = lambda: None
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


class CommitTest(ListenerBase):
    """Part "commit": Scribe is asked during the last silence (2026-12-25)."""
    way = realtime.Way({"commit"})

    def begin(self, way=None):
        from unittest import mock
        lis = self.make()
        self.app._pending, self.app.cfg = None, {}
        lis.voice.cfg, lis.voice.enrolled = {"enabled": False}, True
        lis._quiet = turn.Quiet(Vad(3))
        with mock.patch.object(realtime, "choose", lambda: way or self.way):
            self.wake()
        return lis

    def hush(self, n, amp=0.002):
        self.lis.vad.speech = True               # the usual detector still says "speaking"
        for _ in range(n):
            self.lis._step(block(amp), self.app)

    def test_asked_before_the_end_and_the_words_are_the_same(self):
        lis = self.begin()
        self.speak()
        live = lis._live
        self.assertFalse(live._finishing)
        self.hush(3)
        self.assertTrue(live._finishing)
        self.assertEqual(self.handled, [])       # still listening: nothing is decided yet
        self.end()
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual(len(self.server.sockets), 1)
        self.assertEqual(self.server.sockets[0].commits(), 1)

    def test_he_goes_on_and_all_is_heard_anew_in_one_piece(self):
        import numpy as np
        from jarvis import scribe
        lis = self.begin()
        self.speak()
        first = lis._live
        self.hush(3)
        self.speak(quiet=0)
        self.assertTrue(first.cancelled or first._closed)
        self.assertIsNot(lis._live, first)
        self.end()
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual(len(self.handled), 1)
        ws = self.server.sockets[-1]
        self.assertEqual(ws.audio(),
                         scribe.pcm16(np.concatenate(lis._audio)[lis._speech_at:]))
        self.assertEqual(ws.commits(), 1)

    def test_a_last_word_the_detector_missed_is_heard_too(self):
        lis = self.begin()
        self.speak()
        self.hush(3)
        first = lis._live
        lis._quiet.feed = lambda x: 0.3          # the short detector goes on saying "quiet"
        lis._step(block(0.05), self.app)
        self.assertIsNot(lis._live, first)
        for _ in range(3):                       # not asked again inside that word
            self.assertFalse(lis._live._finishing)
            lis._step(block(0.002), self.app)
        self.hush(3)
        self.assertTrue(lis._live._finishing)
        self.end()
        self.assertGreater(len(self.server.sockets[-1].audio()),
                           len(self.server.sockets[0].audio()))

    def test_a_missed_word_restarts_whisper_with_no_cloud_too(self):
        lis = self.begin()
        lis._live = None                         # no internet
        self.speak()
        self.hush(3)
        lis._early.talking = lambda: again.append(1)
        again = []
        lis._quiet.feed = lambda x: 0.3
        lis._step(block(0.002), self.app)
        self.assertEqual(again, [])
        lis._step(block(0.05), self.app)
        self.assertEqual(again, [1])

    def after_the_commit(self, *amps):
        """He went quiet and Scribe was asked; then these blocks, which the short detector
        takes for silence. Returns whether everything is heard anew."""
        lis = self.begin()
        self.speak()
        self.hush(3)
        first = lis._live
        self.assertTrue(first._finishing)
        lis._quiet.feed = lambda x: 0.3
        for a in amps:
            lis._step(a if hasattr(a, "shape") else block(a), self.app)
        return lis._live is not first

    def test_a_soft_last_word_is_heard_too(self):
        # 2026-12-25: a last word at a tenth of his loudness, 0.3 s after the others, reached
        # neither Scribe nor Whisper.
        self.assertTrue(self.after_the_commit(0.002, 0.03, 0.03))
        self.end()
        self.assertEqual(len(self.server.sockets[-1].audio()) // 2,
                         sum(map(len, self.lis._audio)) - self.lis._speech_at)

    def test_a_word_that_ends_just_after_the_commit_is_heard_too(self):
        a, b = block(0.002), block(0.002)
        a[640:], b[:640] = block(0.09)[640:], block(0.09)[:640]    # 40 ms before it, 40 after
        lis = self.begin()
        self.speak()
        self.hush(2)
        first = lis._live
        lis._step(a, self.app)
        self.assertTrue(first._finishing)
        lis._step(b, self.app)
        self.assertIsNot(lis._live, first)

    def test_soft_music_is_not_him_going_on(self):
        import numpy as np
        lis = self.begin()
        lis.vad.speech = False
        beat = [0.045, 0.024, 0.024, 0.024, 0.024, 0.024]
        k = 0

        def play(n, voice=0.0):
            nonlocal k
            for _ in range(n):
                lis._step(np.maximum(block(voice), block(beat[k % 6])), self.app)
                k += 1
        play(12)
        lis.vad.speech, lis.online.text = True, "open think school"
        play(6, 0.12)
        first = lis._live
        play(3)
        self.assertTrue(first._finishing)
        play(7)
        self.assertIs(lis._live, first)
        self.end()
        self.assertEqual(len(self.server.sockets), 1)

    def test_a_thrown_away_hearing_is_booked_to_its_command(self):
        lis = self.begin()
        self.speak()
        self.hush(3)
        self.speak(quiet=0)
        self.end()
        for s in list(self.server.sockets):
            s.closed.wait(5)
        from test_scribe_live import wait_for
        self.assertTrue(wait_for(lambda: len(self.ledger()) == 2))
        self.assertEqual({x["command"] for x in self.ledger()}, {self.rows()[0]["id"]})

    def test_the_log_says_how_long_before_the_end_scribe_was_asked(self):
        lis = self.begin()
        self.speak()
        self.hush(3)
        lis._live._t_end -= 0.28
        self.end()
        self.assertGreaterEqual(self.rows()[0]["scribe_lead_ms"], 280)
        self.assertRegex(self.logs.text(), r"ms after it was asked, \d+ ms before the end")

    def test_off_nothing_extra_runs(self):
        import threading
        for way, looks in ((realtime.BEFORE, 0), (self.way, 1)):
            lis = self.begin(way)
            looked, at = [], []
            self.app.prefetch_state = lambda: looked.append(1)
            lis.voice.score_cmd = lambda a: at.append(threading.current_thread().name) or 0.5
            self.speak()
            self.end()
            self.assertEqual((len(looked), at), (looks, ["voice-score" if looks else "finish"]))

    def test_after_three_restarts_it_waits_for_the_end(self):
        lis = self.begin()
        for _ in range(4):
            self.speak(quiet=0)
            self.hush(3)
        self.assertFalse(lis._live._finishing)
        self.end()
        self.assertEqual(lis._recommits, 3)
        self.assertEqual(self.handled[0][0], REPLY)

    def test_a_new_listen_starts_afresh(self):
        lis = self.begin()
        self.speak()
        self.hush(3)
        lis._recommits = 3
        lis._open_live()
        self.assertEqual((lis._committed_at, lis._recommits), (None, 0))

    def test_whose_voice_it_is_is_worked_out_beside_the_hearings(self):
        import threading
        lis = self.begin()
        self.server.hold = threading.Event()
        scored = threading.Event()

        def score(audio):
            scored.set()
            return 0.5
        lis.voice.score_cmd = score
        lis.vad.speech = False
        self.speak()
        lis.vad.speech = False
        lis._step(block(0.002), self.app)
        self.assertTrue(scored.wait(2))          # Scribe hasn't answered yet
        self.assertEqual(self.handled, [])
        self.server.hold.set()
        lis._finisher.join(5)
        self.assertEqual(len(self.handled), 1)


class OneSided(unittest.TestCase):
    def test_pairs(self):
        for a, b in (("open it", "don't open it"), ("open it", "do not open it"),
                     ("open it", "should I open it"), ("open it", "open it later"),
                     ("open it", "mat kholo"), ("open it", "open it if I ask")):
            self.assertTrue(turn.one_sided(a, b) and turn.one_sided(b, a), b)
        for a, b in (("open it", "open that"), ("open it", None), ("open it", ""),
                     ("don't open it", "do not open it"), ("open it later", "open it tomorrow"),
                     ("type Don Carter", "tight don't Carter"),
                     ("open popcorn", "open popcorn so I don't click there"),
                     ("open popcorn", "open popcorn. I don't know anything else"),
                     ("skip ten seconds", "skip in ten seconds"),
                     ("forward 10 seconds", "forward in 10 seconds"),
                     ("set a timer for ten minutes", "set a timer in ten minutes"),
                     ("volume to 10", "volume at 10")):
            self.assertFalse(turn.one_sided(a, b), b)
            self.assertFalse(turn.one_sided(b, a), b)

    def test_the_no_anywhere_in_either_hearing(self):
        """ "Please don't" was read as the name "Don" and its "no" erased (review)."""
        for held in ("Please don't close popcorn.", "Hey Jarvis, don't close popcorn.",
                     "Hey Jarvis, don't.", "No, don't.", "No, don't close popcorn",
                     "Close popcorn? No, don't.", "And don\u2019t close popcorn",
                     "Please dont close popcorn", "Please do not close popcorn",
                     "I don't want you to close popcorn", "You don't close popcorn",
                     "Please don`t close popcorn", "Jarvis, you shouldn't close popcorn",
                     "Popcorn band mat karo", "Popcorn mat band karo", "Popcorn band na karo",
                     "Kya main popcorn band karun", "Should we close popcorn",
                     "Close popcorn in ten minutes", "In 10 minutes close popcorn",
                     "Close popcorn in half an hour", "Close popcorn in twenty five minutes",
                     "Close popcorn at 11", "Close popcorn at 11:30 pm",
                     "Das minute mein popcorn band karo", "Close popcorn as soon as this ends"):
            for plain in ("Close popcorn.", "Please don close popcorn"):
                self.assertTrue(turn.one_sided(plain, held), (plain, held))
                self.assertTrue(turn.one_sided(held, plain), (held, plain))


if __name__ == "__main__":
    unittest.main()
