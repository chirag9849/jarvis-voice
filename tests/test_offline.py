"""Claude down or held back by a game: plain requests still work from the local lanes,
nothing guessed (2026-12-25)."""
import unittest
from unittest import mock

from jarvis import fastlane, offline, phoneir, quicklane
from tests.test_followup import _jarvis

GAME = ("answer", {"text": "Claude isn't answering, and a game is running, so I won't use "
                           "the backup brain."})


class Lanes(unittest.TestCase):
    def setUp(self):
        phoneir.enable({"speaker_check": False})
        self.patches = [mock.patch.object(fastlane, "_ON", False),
                        mock.patch.object(quicklane, "_ON", True),
                        mock.patch.object(quicklane, "_NAMES", tuple),
                        mock.patch("jarvis.extras.match",
                                   lambda t, a=None: phoneir.match(t, a))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        phoneir.disable()

    def test_the_plain_requests(self):
        for said, alt, want in [
                ("Pause.", "Pause objective.", ("media", {"action": "pause"})),
                ("Open cinema.", "OpenCNN.", ("phone_scene", {"scene": "projector", "state": "On"})),
                ("Change my speaker to SoundSlick 4.", "Change my speaker to Sound Slick 4.",
                 ("audio_output", {"device": "soundslick 4"})),
                ("Open Netflix on third monitor.", "Open Netflix on Toyota Monitor.",
                 ("open_app", {"name": "Netflix", "monitor": 3}))]:
            with self.subTest(said):
                self.assertEqual(offline.decide(said, alt), want)

    def test_nothing_guessed(self):
        for said, alt in [("Modern Family.", None), ("Shift Brave to third minor.", None),
                          ("Boss!", "Pause"), ("Next.", None), ("Search for cats.", None),
                          ("I will pause the video later.", None),
                          ("Open cinema.", "Close cinema.")]:
            with self.subTest(said):
                self.assertIsNone(offline.decide(said, alt))


class OneSided(unittest.TestCase):
    setUp, tearDown = Lanes.setUp, Lanes.tearDown

    def test_one_hearing_holds_it_back(self):
        for plain in ("Pause.", "Open Netflix on third monitor."):
            self.assertIsNotNone(offline.decide(plain, plain))
            for held in (f"Don't {plain}", f"Should I {plain}", f"{plain} Later.",
                         f"{plain} When this ends."):
                for pair in ((plain, held), (held, plain)):
                    self.assertIsNone(offline.decide(*pair), pair)


class InTheApp(unittest.TestCase):
    def run_it(self, brain, **meta):
        j = _jarvis(False)
        j.extras_on = True
        j.road = None
        entry, ran, boxes = {"heard": "Pause."}, [], []

        def feed(text, name, args, m):
            ran.append((name, args))
            raise StopIteration

        def ask(*a):
            a[4].update(brain="none")
            return brain()

        with mock.patch.object(j, "_ask_brain", ask), \
                mock.patch.object(j, "_extras_on", lambda: True), \
                mock.patch.object(j, "_habit_lane", lambda *a, **k: None), \
                mock.patch.object(j, "_context_now", lambda *a, **k: ""), \
                mock.patch.object(j, "_feed_second_brain", feed), \
                mock.patch.object(j, "_flash", lambda t, **k: boxes.append(t)), \
                mock.patch("jarvis.extras.match", lambda *a, **k: None), \
                mock.patch("jarvis.extras.asks", lambda t: None), \
                mock.patch("jarvis.extras.answer_pending", lambda t: None), \
                mock.patch("jarvis.split.voice", return_value=None), \
                mock.patch.object(fastlane, "_ON", False), \
                mock.patch.object(quicklane, "_ON", False):
            try:
                j._decide_and_act("Pause.", 0.0, None, entry, meta)
            except StopIteration:
                pass
        return entry, ran, boxes

    def test_a_game_holds_the_backup(self):
        entry, ran, _ = self.run_it(lambda: GAME, alt="Pause objective.")
        self.assertEqual(ran, [("media", {"action": "pause"})])
        self.assertEqual((entry["source"], entry["brain"]), ("offline", "offline"))

    def test_both_brains_failed(self):
        def boom():
            raise TimeoutError("down")
        entry, ran, _ = self.run_it(boom)
        self.assertEqual(ran, [("media", {"action": "pause"})])

    def test_never_after_an_unsure_wake(self):
        entry, ran, _ = self.run_it(lambda: GAME, unsure=True)
        self.assertNotIn(("media", {"action": "pause"}), ran)


if __name__ == "__main__":
    unittest.main()
