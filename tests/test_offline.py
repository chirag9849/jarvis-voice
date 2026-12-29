"""Claude down or held back by a game: plain requests still work from the local lanes,
nothing guessed (2026-12-25)."""
import unittest
from unittest import mock

from jarvis import fastlane, offline, phoneir, quicklane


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
                 ("open_app", {"name": "Netflix", "monitor": 3})),
                ("Volume up.", "Volume cup.", ("volume", {"direction": "up"})),
                ("Next song.", None, ("media", {"action": "next"})),
                ("Minimize Spotify.", "Minimise Shopify.", ("window", {"action": "minimize", "app": "Spotify"})),
                ("Open the Downloads folder.", None, ("open_place", {"query": "Downloads", "kind": "folder"}))]:
            with self.subTest(said):
                self.assertEqual(offline.decide(said, alt), want)

    def test_nothing_guessed(self):
        for said, alt in [("Modern Family.", None), ("Shift Brave to third minor.", None),
                          ("Boss!", "Pause"), ("Next.", None), ("Search for cats.", None),
                          ("I will pause the video later.", None),
                          ("Open cinema.", "Close cinema."), ("Close Spotify.", None),
                          ("Close this tab.", None), ("Search YouTube for lofi.", None)]:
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


if __name__ == "__main__":
    unittest.main()
