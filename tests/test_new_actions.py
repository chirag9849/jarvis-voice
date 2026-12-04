import unittest

from jarvis.commands import match
from jarvis.tools import _fuzzy_pick, _short_device

DEVICES = ["Voicemeeter Input (VB-Audio Voicemeeter VAIO)", "Headphones (Sound Slick IV)",
           "XB253Q (NVIDIA High Definition Audio)", "Speakers (iFi (by AMR) HD+ USB Audio)",
           "SGD SX8 (NVIDIA High Definition Audio)", "Speakers (NVIDIA Broadcast)"]
NETWORKS = ["Lemonjuice", "Priya Nair", "Dorm-YL", "Meera", "Dev’s iPhone"]


def pick(said, names, **kw):
    return _fuzzy_pick(said, {n: n for n in names}, **kw)


GENERIC = {"headphones": ("headphone", "headset"), "speakers": ("speakers",)}


class AskBack(unittest.TestCase):
    def test_vague_requests_ask(self):
        for said in ["play a video", "open some videos", "play some music", "play a song",
                     "watch a movie", "play something", "put on a show"]:
            got = match(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got[0], "ask", said)

    def test_specific_requests_dont_ask(self):
        self.assertEqual(match("play lofi on youtube")[0], "youtube_play")
        self.assertEqual(match("play the next episode")[0], "next_episode")
        self.assertEqual(match("play")[0], "media")


class Speaker(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(match("switch speaker to headphones"),
                         ("audio_output", {"device": "headphones"}))
        self.assertEqual(match("change the sound output to ifi"),
                         ("audio_output", {"device": "ifi"}))
        self.assertEqual(match("switch to speakers"), ("audio_output", {"device": "speakers"}))
        self.assertEqual(match("play the sound on my monitor"),
                         ("audio_output", {"device": "monitor"}))

    def test_matching_real_devices(self):
        self.assertEqual(pick("headphones", DEVICES, generic=GENERIC), "Headphones (Sound Slick IV)")
        self.assertEqual(pick("sound slick", DEVICES), "Headphones (Sound Slick IV)")
        self.assertEqual(pick("ifi", DEVICES), "Speakers (iFi (by AMR) HD+ USB Audio)")
        self.assertEqual(pick("speakers", DEVICES, generic=GENERIC),
                         "Speakers (iFi (by AMR) HD+ USB Audio)")      # Broadcast excluded
        self.assertEqual(pick("XB253Q", DEVICES), "XB253Q (NVIDIA High Definition Audio)")
        self.assertIsNone(pick("monitor", DEVICES))                     # ambiguous -> ask

    def test_short_names(self):
        self.assertEqual(_short_device("Headphones (Sound Slick IV)"), "Sound Slick IV headphones")
        self.assertEqual(_short_device("XB253Q (NVIDIA High Definition Audio)"), "XB253Q")


class WiFi(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(match("switch my internet to priya nair"),
                         ("wifi_connect", {"network": "priya nair"}))
        self.assertEqual(match("change wifi to lemonjuice"), ("wifi_connect", {"network": "lemonjuice"}))
        self.assertEqual(match("connect to dev's iphone hotspot"),
                         ("wifi_connect", {"network": "dev's iphone"}))

    def test_matching_real_networks(self):
        self.assertEqual(pick("priya nair", NETWORKS), "Priya Nair")
        self.assertEqual(pick("priya", NETWORKS), "Priya Nair")
        self.assertEqual(pick("dev's iphone", NETWORKS), "Dev’s iPhone")
        self.assertEqual(pick("dorm", NETWORKS), "Dorm-YL")
        self.assertEqual(pick("lemon juice", NETWORKS), "Lemonjuice")
        self.assertIsNone(pick("office", NETWORKS))


if __name__ == "__main__":
    unittest.main()
