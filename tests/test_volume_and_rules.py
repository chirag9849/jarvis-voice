"""An app's own volume, exact PC volume with the old level kept, number answers, glued
command words and rules taught by voice (design note: "I asked it to
change Spotify volume. It changed my PC volume, and then I asked it to change it back";
"open Claude" not caught; "if I explain it directly to Jarvis, then it learns from that").
Fake volumes only: never the owner's real PC or app volume."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import brain, tools
from jarvis.duck import Ducker, _Ducked
from jarvis.memory import Memory


class FakeVol:
    def __init__(self, level):
        self.level = level

    def GetMasterVolume(self):
        return self.level

    def SetMasterVolume(self, v, ctx):
        self.level = v


def make_tools(memory=None):
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = {"general": {"browser": "x"}}
    t.memory = memory or mock.Mock()
    t.ducker = None
    return t


class AppVolumeTest(unittest.TestCase):
    def setUp(self):
        # The app's own slider is jarvis.appvolume (test_input_and_allowed); here: none,
        # so the mixer path runs (never his real windows).
        from jarvis import appvolume
        p = mock.patch.object(appvolume, "set_level", side_effect=LookupError("no slider"))
        p.start()
        self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.spot, self.brave = FakeVol(1.0), FakeVol(0.5)
        self.sessions = [("spotify.exe", 10, 1, self.spot), ("brave.exe", 20, 1, self.brave)]
        self.ducker = Ducker(state_file=Path(self.tmp.name) / "ducked.json",
                             lister=lambda: self.sessions, sync=True, duck_to=0.15)

    def test_names(self):
        self.assertEqual(tools.volume_app("Spotify")[1], "Spotify")
        self.assertEqual(tools.volume_app("YouTube")[0], {"brave.exe", "chrome.exe",
                                                          "msedge.exe"})
        self.assertEqual(tools.volume_app(""), (set(), ""))
        self.assertEqual(tools.volume_app("PC"), (set(), ""))

    def test_spotify_set_leaves_the_pc_alone(self):
        t = make_tools()
        t.ducker = self.ducker
        with mock.patch.object(tools, "system_volume") as pc:
            plan = t.plan("volume", {"direction": "set", "level": 40, "app": "spotify"})
            self.assertIsNone(plan.run())
        pc.assert_not_called()
        self.assertAlmostEqual(self.spot.level, 0.4)
        self.assertEqual(self.brave.level, 0.5)
        self.assertEqual(plan.label, "Spotify volume 40% (was 100%)")

    def test_set_while_ducked_survives_the_volume_coming_back(self):
        # 12:05: the wake turned Spotify down; the command's level must stay after.
        self.ducker._do_duck()
        self.assertAlmostEqual(self.spot.level, 0.15)
        before, after = self.ducker.app_level({"spotify.exe"}, 0.4)
        self.assertEqual((before, after), (1.0, 0.4))     # "was": before the duck
        self.ducker._do_restore(0.0)
        self.assertAlmostEqual(self.spot.level, 0.4)
        self.assertAlmostEqual(self.brave.level, 0.5)      # the other app came back up

    def test_up_down_and_not_playing(self):
        self.assertEqual(self.ducker.app_level({"brave.exe"}, step=0.1)[1], 0.6)
        self.assertEqual(self.ducker.app_level({"vlc.exe"}, 0.3), (None, None))
        t = make_tools()
        t.ducker = self.ducker
        out = t.plan("volume", {"direction": "set", "level": 30, "app": "vlc"}).run()
        self.assertEqual(out, "VLC isn't playing any sound, so it has no volume to set.")


class PcVolumeTest(unittest.TestCase):
    def test_exact_level_and_was(self):
        t = make_tools()
        calls = []

        def fake(level=None):
            calls.append(level)
            return 0.24
        with mock.patch.object(tools, "system_volume", side_effect=fake):
            plan = t.plan("volume", {"direction": "set", "level": 80})
            plan.run()
            self.assertEqual(plan.label, "Volume 80% (was 24%)")
            plan = t.plan("volume", {"direction": "up"})
            plan.run()
            self.assertEqual(plan.label, "Volume 34% (was 24%)")
        self.assertEqual(calls, [None, 0.8, None, 0.34])

    def test_keys_when_the_exact_way_fails(self):
        t = make_tools()
        with mock.patch.object(tools, "system_volume", side_effect=OSError("no device")), \
                mock.patch.object(tools, "_tap") as tap:
            t.plan("volume", {"direction": "set", "level": 40}).run()
        self.assertEqual([c.args for c in tap.call_args_list],
                         [(tools.VK["volume_down"], 50), (tools.VK["volume_up"], 20)])


class HeardRightTest(unittest.TestCase):
    NOTE = ('Earlier the user said: "Set Spotify audio to-". You asked: "What volume should '
            'I set Spotify to?". The request below is their answer; combine both and act.')

    def test_a_number_answers_a_number_question(self):
        args = {"direction": "set", "level": 40, "app": "spotify"}
        self.assertTrue(brain.answer_fits("40%.", "40%", "volume", args, self.NOTE))
        self.assertEqual(brain.sanity_check("40%.", "volume", args, self.NOTE, alt="40%",
                                            answering=True), ("volume", args))
        self.assertFalse(brain.answer_fits("40%.", None, "volume",
                                           {"direction": "set", "level": 30}, self.NOTE))

    def test_change_it_back(self):
        last = {"tool": "volume", "args": {"direction": "set", "level": 80}, "heard": "x",
                "age": 20.0, "did": "Volume 80% (was 24%)"}
        for said in ("Change it back.", "Put it back", "Undo that"):
            self.assertEqual(brain.sanity_check(said, "volume",
                                                {"direction": "set", "app": "spotify"},
                                                None, last=last),
                             ("volume", {"direction": "set", "level": 24}), said)
        spot = dict(last, args={"direction": "set", "level": 40, "app": "spotify"},
                    did="Spotify volume 40% (was 100%)")
        self.assertEqual(brain.volume_back("change it back", spot),
                         {"direction": "set", "level": 100, "app": "spotify"})
        self.assertIsNone(brain.volume_back("change it back", dict(last, age=300.0)))
        self.assertIsNone(brain.volume_back("turn it up", last))

    def test_glued_command_words(self):
        self.assertEqual(brain.unglue("OpenClod."), "Open Clod.")
        self.assertEqual(brain.unglue("Opened the door"), "Opened the door")
        self.assertEqual(brain.sanity_check("OpenClod.", "open_app", {"name": "Claude"}, None,
                                            alt="OpenGuard."),
                         ("open_app", {"name": "Claude"}))


class TaughtRulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.m = Memory(Path(self.tmp.name) / "m.json")

    def test_learn_show_and_forget(self):
        t = make_tools(self.m)
        out = t.plan("remember", {"text": "Spotify volume is Spotify's own level, not the "
                                          "PC volume", "kind": "rule"}).run()
        self.assertTrue(out.startswith("Learned: Spotify volume is Spotify's own level"))
        t.plan("remember", {"text": "The big screen means monitor 2", "kind": "rule"}).run()
        t.plan("remember", {"text": "the big screen means monitor 2.", "kind": "rule"}).run()
        self.assertEqual(len(self.m.data["rules"]), 2)            # a copy replaces
        prompt = self.m.as_prompt()
        self.assertIn("Rules the user taught you", prompt)
        self.assertIn("- The big screen means monitor 2", prompt.replace("the big", "The big"))
        out = t.plan("forget_rule", {"about": "the rule about Spotify volume"}).run()
        self.assertTrue(out.startswith("Forgot the rule: Spotify volume"))
        self.assertEqual(t.plan("forget_rule", {}).run(),
                         "Forgot the rule: the big screen means monitor 2.")
        self.assertEqual(t.plan("forget_rule", {}).run(), "I have no rule like that.")
        self.assertEqual(Memory(Path(self.tmp.name) / "m.json").data["rules"], [])

    def test_an_explanation_is_a_request_to_learn(self):
        args = {"text": "Spotify volume is separate from the PC volume", "kind": "rule"}
        self.assertEqual(brain.sanity_check("PC volume and Spotify volume are different.",
                                            "remember", args, None),
                         ("remember", args))
        self.assertEqual(brain.sanity_check("he said PC volume and Spotify volume are "
                                            "different", "remember", args, None),
                         ("ignore", {}))


if __name__ == "__main__":
    unittest.main()
