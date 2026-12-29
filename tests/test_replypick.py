"""jarvis.replypick (a reply matched to one of the choices a question listed, design note: "NBX YL" for "NBX-YL") and its wiring in app.py, tools._fuzzy_pick,
pccontrol._answer and profiles.parse_choice. Made-up names and a fake Claude client
only: no real model, no windows, media or volume."""
import unittest
from unittest import mock

from jarvis import replypick as rp

NETS = ["NBX-YL", "NBX-Guest", "Home 5G"]
WIFI_Q = "Which network: NBX-YL, NBX-Guest, Home 5G?"
SPEAKERS = ["Voicemeeter Input", "Sound Slick IV headphones", "iFi HD+ speakers", "Line"]
SPEAKER_Q = "Which speaker: " + ", ".join(SPEAKERS) + "?"


class Local(unittest.TestCase):
    def test_the_same_name_written_another_way(self):
        for said in ("NBX YL", "nbx yl.", "NBX_YL", "nbxyl", "N B X why L", "N B X Y L",
                     "the NBX YL one", "NBX YL network"):
            with self.subTest(said=said):
                got = rp.local(said, None, NETS)
                self.assertIsNotNone(got)
                self.assertEqual(got.choice, "NBX-YL")
        self.assertEqual(rp.local("home five g", None, NETS).choice, "Home 5G")
        self.assertEqual(rp.local("HDMI one", None, ["HDMI 1", "HDMI 2"]).choice, "HDMI 1")

    def test_counted(self):
        self.assertEqual(rp.local("the second one", None, NETS).choice, "NBX-Guest")
        self.assertEqual(rp.local("number 3", None, NETS).choice, "Home 5G")
        self.assertEqual(rp.local("the last one", None, NETS).choice, "Home 5G")
        self.assertIsNone(rp.local("the fifth one", None, NETS))

    def test_part_and_sound(self):
        devs = ["Sony WH-1000XM4", "AirPods Pro"]
        self.assertEqual(rp.local("the Sony", None, devs).choice, "Sony WH-1000XM4")
        self.assertEqual(rp.local("air pods", None, devs).choice, "AirPods Pro")
        self.assertEqual(rp.local("display port", None, ["HDMI 1", "DisplayPort"]).choice,
                         "DisplayPort")

    def test_a_speaker_number_as_said(self):
        # 2026-12-25 (his 15 Dec): "Sound Slick 4" / "Sounds like four" after "Which
        # speaker?" was refused, the list says IV.
        for said, alt in (("Sound Slick 4.", "Sounds like four."), ("SoundClick 4", None),
                          ("sound click four", None)):
            with self.subTest(said=said):
                self.assertEqual(rp.local(said, alt, SPEAKERS).choice,
                                 "Sound Slick IV headphones")
        for said in ("Sounds like one", "my TV", "Bluetooth"):
            with self.subTest(said=said):
                self.assertIsNone(rp.local(said, None, SPEAKERS))
        # By sound, so a strict list (PC controls) never takes it.
        self.assertIsNone(rp.local("SoundClick 4", None, SPEAKERS, strict=True))

    def test_no_clear_winner(self):
        self.assertIsNone(rp.local("NBX", None, NETS))           # fits two
        self.assertIsNone(rp.local("banana", None, NETS))
        # The two hearings name different choices: not clear.
        self.assertIsNone(rp.local("NBX YL", "NBX guest", NETS))
        # One hearing clear, the other says nothing useful: taken.
        self.assertEqual(rp.local("NBX YL", "banana", NETS).choice, "NBX-YL")

    def test_strict_never_by_sound(self):
        self.assertIsNone(rp.local("display pour", None, ["HDMI 1", "DisplayPort"],
                                   strict=True))

    def test_is_reply(self):
        self.assertTrue(rp.is_reply("NBX YL"))
        self.assertFalse(rp.is_reply("play some music on Spotify"))
        self.assertFalse(rp.is_reply("no, never mind"))
        self.assertFalse(rp.is_reply("one two three four five six seven"))


class Options(unittest.TestCase):
    def test_lists(self):
        self.assertEqual(rp.options(WIFI_Q), NETS)
        self.assertEqual(rp.options("Screen 2: HDMI 1 or DisplayPort?"),
                         ["HDMI 1", "DisplayPort"])
        self.assertEqual(rp.options("Which one: Sony WH-1000XM4, or AirPods Pro?"),
                         ["Sony WH-1000XM4", "AirPods Pro"])
        self.assertEqual(rp.options("Which Netflix profile? Say its name or number. "
                                    "I see Asha, Ravi and Kids."), ["Asha", "Ravi", "Kids"])

    def test_no_list(self):
        for q in ("Which show?", 'Type "hello"?', "What volume should I set Spotify to?",
                  'I heard "Alpha" or "Beta", which did you mean?', ""):
            with self.subTest(q=q):
                self.assertEqual(rp.options(q), [])


class ToolsSide(unittest.TestCase):
    def test_wifi_fuzzy_pick_is_mains(self):
        # 2026-12-04 check, fault 3: Wi-Fi keeps main's own match. "home" with two
        # saved "Home ..." networks asks, never connects.
        from jarvis import tools
        opts = {n: n for n in NETS}
        self.assertEqual(tools._fuzzy_pick("NBX YL", opts), "NBX-YL")
        two = {"Home WiFi": "Home WiFi", "Home 5G": "Home 5G"}
        self.assertIsNone(tools._fuzzy_pick("home", two))
        self.assertIsNone(tools._fuzzy_pick("home network", two))

    def test_profiles_parse_choice(self):
        from jarvis import profiles
        self.assertEqual(profiles.parse_choice("Ravi"), ("name", "Ravi"))

    def test_pccontrol_answer(self):
        from jarvis import pccontrol
        opts = {"HDMI 1": {"input": 17}, "DisplayPort": {"input": 15}}
        with mock.patch.dict(pccontrol._pending, {}, clear=True), \
                mock.patch.object(pccontrol, "_get",
                                  side_effect=lambda k: (lambda: 100.0)):
            pccontrol._ask_back("monitor_input", opts)
            self.assertEqual(pccontrol._answer("display port"),
                             ("monitor_input", {"input": 15}))
            self.assertIsNone(pccontrol._answer("play some music"))

    def test_pccontrol_the_hdmi_one_asks(self):
        # 2026-12-04 check, fault 4: two HDMI inputs, "the HDMI one" is not HDMI 1.
        from jarvis import pccontrol
        opts = {"HDMI 1": {"input": 17}, "HDMI 2": {"input": 18},
                "DisplayPort": {"input": 15}}
        with mock.patch.dict(pccontrol._pending, {}, clear=True), \
                mock.patch.object(pccontrol, "_get",
                                  side_effect=lambda k: (lambda: 100.0)):
            pccontrol._ask_back("monitor_input", opts)
            self.assertIsNone(pccontrol._answer("the hdmi one"))
        self.assertIsNone(rp.local("the HDMI one", None, list(opts)))


if __name__ == "__main__":
    unittest.main()
