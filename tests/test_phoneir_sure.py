"""jarvis.phoneir "make sure" for the speaker (speaker_check). Fakes only: a fake Sinric
request function, a fake speaker that toggles on each IR code that reaches it, a fake
Windows output list and a fake clock. Never the network, his phone or his speaker."""
import unittest
from unittest import mock

from jarvis import pcaudio, phoneir
from jarvis.tools import ToolError

KEY = "test-key-123"
PROJ, SPK, CIN = ("6650aaaa0000000000000001", "6650aaaa0000000000000002",
                  "6650aaaa0000000000000003")
DEVICES = {"success": True, "devices": [
    {"id": PROJ, "name": "Projector"}, {"id": SPK, "name": "Speaker"},
    {"id": CIN, "name": "Cinema"}]}
OK = {"success": True, "message": "OK. Your message has been queued for processing."}
NAME = "Headphones (Sound Slick IV)"
TWIN = "Headset (Sound Slick IV Hands-Free)"


class Clock:
    def __init__(self):
        self.t = 1000.0


class Speaker:
    """A speaker whose power code TOGGLES (Home IR's NEC 0x01). `hits`: for each speaker
    code the phone fires, did the IR reach it. It shows in Windows' list `connect_s`
    after it turns on, and leaves it `drop_s` after it turns off."""

    def __init__(self, clock, on=False, hits=(True,), connect_s=4.0, drop_s=1.0,
                 fire_delay_s=0.0):
        self.clock, self.on = clock, on
        self.hits = list(hits)
        self.connect_s, self.drop_s, self.fire_delay_s = connect_s, drop_s, fire_delay_s
        self.listed_from = 0.0 if on else None     # when it shows in the list
        self.gone_from = None
        self.codes = 0

    def ir(self):
        hit = self.hits.pop(0) if self.hits else False
        self.codes += 1
        if not hit:
            return
        at = self.clock.t + self.fire_delay_s
        self.on = not self.on
        if self.on:
            self.listed_from, self.gone_from = at + self.connect_s, None
        else:
            self.gone_from = at + self.drop_s

    def listed(self) -> bool:
        t = self.clock.t
        if self.gone_from is not None and t >= self.gone_from:
            return False
        return self.listed_from is not None and t >= self.listed_from


class FakeApi:
    def __init__(self, speaker):
        self.speaker, self.calls = speaker, []

    def __call__(self, method, path, key, body, timeout):
        self.calls.append((method, path))
        if method == "GET" and path == "/devices":
            return 200, DEVICES
        if method == "GET":
            return 200, {"success": True, "device": {"isOnline": True}}
        if path == f"/devices/{SPK}/action":
            self.speaker.ir()
        return 200, OK


class FakeWorld(phoneir.World):
    def __init__(self, clock, speaker, others=("Speakers (Realtek(R) Audio)",)):
        self.clock, self.speaker, self.others = clock, speaker, list(others)
        self.busy = None
        self.unreadable = False
        self.stop_at = None
        self.said = []
        self.looks = 0
        self.paired = [NAME, TWIN, "Speakers (Realtek(R) Audio)"]   # every state

    def names(self):
        if self.unreadable:
            raise OSError("no COM")
        out = list(self.others)
        if self.speaker.listed():
            out += [NAME, TWIN]
        return out

    def present(self, name):
        self.looks += 1
        return pcaudio.speaker_present(name, names=self.names)

    def known(self, name):
        return pcaudio.speaker_known(name, names=lambda: list(self.paired))

    def audio_busy(self):
        return self.busy

    def cancelled(self):
        return self.stop_at is not None and self.clock.t >= self.stop_at

    def say(self, status, text):
        self.said.append(text)

    def sleep(self, s):
        self.clock.t += s

    def now(self):
        return self.clock.t


class Base(unittest.TestCase):
    CFG = {"speaker_check": True}
    SPEAKER = {}

    def setUp(self):
        phoneir.enable(dict(self.CFG))
        self.clock = Clock()
        self.speaker = Speaker(self.clock, **self.SPEAKER)
        self.api = FakeApi(self.speaker)
        self.world = FakeWorld(self.clock, self.speaker)
        self.patches = [mock.patch.object(phoneir, "_read_var", return_value=KEY),
                        mock.patch.object(phoneir, "_request", side_effect=self.api),
                        mock.patch.object(phoneir, "WORLD", self.world),
                        mock.patch.object(phoneir.time, "sleep",
                                          side_effect=self.world.sleep)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        phoneir.disable()

    def run_plan(self, scene, state="On"):
        return phoneir.plan("phone_scene", {"scene": scene, "state": state}).run()

    def speaker_posts(self):
        return [c for c in self.api.calls if c == ("POST", f"/devices/{SPK}/action")]


class PresentTests(unittest.TestCase):
    def test_reads_windows_list_and_skips_the_hands_free_twin(self):
        self.assertTrue(pcaudio.speaker_present("Sound Slick", names=lambda: [NAME]))
        self.assertTrue(pcaudio.speaker_present("sound slick", names=lambda: [TWIN, NAME]))
        self.assertFalse(pcaudio.speaker_present("Sound Slick", names=lambda: [TWIN]))
        self.assertFalse(pcaudio.speaker_present("Sound Slick",
                                                 names=lambda: ["Speakers (Realtek)"]))

    def test_cant_tell(self):
        def broken():
            raise OSError("COM")
        self.assertIsNone(pcaudio.speaker_present("Sound Slick", names=broken))
        self.assertIsNone(pcaudio.speaker_present("Sound Slick", names=lambda: []))
        self.assertIsNone(pcaudio.speaker_present("", names=lambda: [NAME]))


class OnFirstTime(Base):
    def test_popcorn_comes_on_first_time(self):
        out = self.run_plan("popcorn")
        self.assertEqual(out, "Told your phone to turn the projector on. Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)
        self.assertTrue(any("Checking the speaker" in t for t in self.world.said))

    def test_jukebox_comes_on_first_time(self):
        out = self.run_plan("speaker")
        self.assertEqual(out, "Told your phone to turn the speaker on. Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 1)


class OnSecondTry(Base):
    # Resends only with a "discrete" code (2026-12-04 check: a toggle is never resent).
    CFG = {"speaker_check": True, "speaker_code": "discrete"}
    SPEAKER = {"hits": (False, True)}

    def test_popcorn_second_try(self):
        out = self.run_plan("popcorn")
        self.assertEqual(out, "Told your phone to turn the projector on. Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertTrue(self.speaker.on)
        self.assertTrue(any("Sending again (2 of 3)" in t for t in self.world.said))

    def test_jukebox_second_try(self):
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 2)


class NeverOn(Base):
    CFG = {"speaker_check": True, "speaker_code": "discrete"}
    SPEAKER = {"hits": (False, False, False, False)}

    def test_never_comes_on(self):
        out = self.run_plan("popcorn")
        self.assertEqual(out, "Told your phone to turn the projector on. Speaker did not "
                              "come on after 3 tries. The phone's signal may not be "
                              "reaching it.")
        self.assertEqual(len(self.speaker_posts()), 3)
        # The waits: 4.5 + 20 for the first send, 20 after each resend (+ 1.5 split gap).
        self.assertAlmostEqual(self.clock.t - 1000.0, 1.5 + 24.5 + 20 + 20, delta=1.0)

    def test_tries_setting(self):
        phoneir.enable({"speaker_check": True, "speaker_tries": 2,
                        "speaker_code": "discrete"})
        out = self.run_plan("speaker")
        self.assertIn("after 2 tries", out)
        self.assertEqual(len(self.speaker_posts()), 2)


class AlreadyOn(Base):
    SPEAKER = {"on": True}

    def test_popcorn_leaves_a_speaker_that_is_on(self):
        out = self.run_plan("popcorn")
        self.assertEqual(self.speaker_posts(), [])
        self.assertTrue(self.speaker.on)          # today's code would toggle it OFF
        self.assertIn("already on", out)
        self.assertIn(("POST", f"/devices/{PROJ}/action"), self.api.calls)

    def test_jukebox_leaves_it(self):
        self.assertEqual(self.run_plan("speaker"), "Speaker is already on.")
        self.assertEqual(self.speaker_posts(), [])


class SlowConnectToggle(Base):
    # The first code works but Bluetooth takes 14 s to show up (longer than the 12 s
    # wait for a lone speaker). A resend before then would toggle it back OFF.
    SPEAKER = {"connect_s": 14.0}

    def test_never_toggled_off_while_it_connects(self):
        phoneir.enable({"speaker_check": True, "speaker_wait_s": 15.0})
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)

    def test_popcorn_hold_covers_the_phone_delay(self):
        # Home IR fires the speaker ~4.5 s after Jarvis sends it in popcorn; with a
        # 10 s connect it shows ~14.5 s after the send: inside 4.5 + 12, so no resend.
        self.speaker.fire_delay_s, self.speaker.connect_s = 4.5, 10.0
        out = self.run_plan("popcorn")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)

    def test_window_ends_with_a_look(self):
        # It shows up exactly as the window ends: the closing look sees it, no resend.
        phoneir.enable({"speaker_check": True, "speaker_wait_s": 14.0,
                        "speaker_poll_s": 5.0})
        out = self.run_plan("speaker")
        self.assertEqual(len(self.speaker_posts()), 1, out)
        self.assertTrue(self.speaker.on)


class DiscreteCode(Base):
    SPEAKER = {"hits": (False, True)}

    def test_discrete_code_resends_after_the_full_wait(self):
        phoneir.enable({"speaker_check": True, "speaker_code": "discrete"})
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertGreaterEqual(self.clock.t - 1000.0, 20.0)


class OffTests(Base):
    SPEAKER = {"on": True}

    def test_off_that_sticks(self):
        out = self.run_plan("speaker", "Off")
        self.assertEqual(out, "Told your phone to turn the speaker off. Speaker is off.")
        self.assertFalse(self.speaker.on)
        self.assertEqual(len(self.speaker_posts()), 1)

    def test_off_resent_when_still_there(self):
        phoneir.enable({"speaker_check": True, "speaker_code": "discrete"})
        self.speaker.hits = [False, True]
        out = self.run_plan("speaker", "Off")
        self.assertTrue(out.endswith("Speaker is off."), out)
        self.assertEqual(len(self.speaker_posts()), 2)

    def test_popcorn_off(self):
        out = self.run_plan("popcorn", "Off")
        self.assertEqual(out, "Told your phone to turn the projector off. Speaker is off.")

    def test_off_when_already_off_sends_nothing(self):
        self.speaker.on, self.speaker.listed_from = False, None
        self.assertEqual(self.run_plan("speaker", "Off"), "Speaker is already off.")
        self.assertEqual(self.speaker_posts(), [])
        self.assertFalse(self.speaker.on)         # today's code would toggle it ON


class CantTell(Base):
    def test_unreadable_list_behaves_as_today(self):
        self.world.unreadable = True
        self.assertEqual(self.run_plan("popcorn"),
                         "Told your phone to turn the projector and speaker on.")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertEqual(self.world.said, [])
        self.assertEqual(self.run_plan("speaker"), "Told your phone to turn the speaker on.")

    def test_list_breaks_mid_wait_says_nothing_new(self):
        self.speaker.hits = [False]

        orig = self.world.sleep

        def sleep(s):
            orig(s)
            if self.clock.t > 1006:
                self.world.unreadable = True
        self.world.sleep = sleep
        out = self.run_plan("speaker")
        self.assertEqual(out, "Told your phone to turn the speaker on.")
        self.assertEqual(len(self.speaker_posts()), 1)

    def test_call_or_dictation_holding_the_audio(self):
        self.world.busy = "Zoom"
        self.assertEqual(self.run_plan("popcorn"),
                         "Told your phone to turn the projector and speaker on.")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertEqual(self.world.said, [])


class StopWord(Base):
    SPEAKER = {"hits": (False, True)}

    def test_terminate_ends_the_wait_and_sends_no_more(self):
        self.world.stop_at = 1000.0 + 8.0
        out = self.run_plan("popcorn")
        self.assertTrue(out.endswith("Stopped checking the speaker."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertLess(self.clock.t - 1000.0, 9.0)


class BlindFeedback(Base):
    """The speaker turns on but never shows in the list (the PC's Bluetooth is off, or
    it joined the phone instead). The toggle goes once: "could not confirm"."""

    def test_toggle_sent_once(self):
        self.speaker.hits = [True, True, True]
        self.speaker.connect_s = 10_000.0
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Could not confirm the speaker came on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)


class CheckFixes(Base):
    """2026-12-04 independent check, fault 5."""

    def test_toggle_never_resent_on_a_slow_reconnect(self):
        # Send 1 works but Bluetooth takes 18 s (more than the old 12 s wait). The
        # default wait (20 s) sees it; no second toggle.
        self.speaker.connect_s = 18.0
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)
        self.assertGreater(phoneir.DEFAULTS["speaker_wait_s"], 15.0)

    def test_timeout_with_a_toggle_says_could_not_confirm(self):
        self.speaker.hits = [False, True]
        out = self.run_plan("popcorn")
        self.assertTrue(out.endswith("Could not confirm the speaker came on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)

    def test_unknown_device_name_sends_nothing(self):
        self.world.paired = ["Speakers (Realtek(R) Audio)"]
        for state in ("Off", "On"):
            with self.subTest(state=state):
                out = self.run_plan("speaker", state)
                self.assertIn("can't find a sound device", out)
                self.assertNotIn("already", out)
                self.assertEqual(self.speaker_posts(), [])
        out = self.run_plan("popcorn")
        self.assertIn("can't find a sound device", out)
        self.assertEqual(self.speaker_posts(), [])
        self.assertIn(("POST", f"/devices/{PROJ}/action"), self.api.calls)


class OffByDefault(unittest.TestCase):
    """With speaker_check off (it is on by default since 2026-12-04), the requests sent
    and the box text are the same as before this change, whatever the speaker does."""

    OLD = {("popcorn", "On"): "Told your phone to turn the projector and speaker on.",
           ("popcorn", "Off"): "Told your phone to turn the projector and speaker off.",
           ("speaker", "On"): "Told your phone to turn the speaker on.",
           ("speaker", "Off"): "Told your phone to turn the speaker off.",
           ("projector", "On"): "Told your phone to turn the projector on."}
    OLD_CALLS = {"popcorn": ["/devices", f"/devices/{PROJ}", f"/devices/{PROJ}/action",
                             f"/devices/{SPK}", f"/devices/{SPK}/action"],
                 "speaker": ["/devices", f"/devices/{SPK}", f"/devices/{SPK}/action"],
                 "projector": ["/devices", f"/devices/{PROJ}", f"/devices/{PROJ}/action"]}

    def test_default_is_on(self):
        self.assertTrue(phoneir.DEFAULTS["speaker_check"])

    def test_identical_to_before(self):
        for on in (False, True):
            for (scene, state), text in self.OLD.items():
                with self.subTest(scene=scene, state=state, speaker_on=on):
                    phoneir.enable({"speaker_check": False})
                    clock = Clock()
                    speaker = Speaker(clock, on=on, hits=(False,))
                    api = FakeApi(speaker)
                    world = mock.Mock(spec=phoneir.World)
                    with mock.patch.object(phoneir, "_read_var", return_value=KEY), \
                            mock.patch.object(phoneir, "_request", side_effect=api), \
                            mock.patch.object(phoneir, "WORLD", world), \
                            mock.patch.object(phoneir.time, "sleep") as slept:
                        out = phoneir.plan("phone_scene",
                                           {"scene": scene, "state": state}).run()
                    phoneir.disable()
                    self.assertEqual(out, text)
                    self.assertEqual([c[1] for c in api.calls], self.OLD_CALLS[scene])
                    self.assertEqual(world.mock_calls, [])     # never looked, never said
                    if scene == "popcorn":
                        slept.assert_called_once_with(1.5)
                    else:
                        slept.assert_not_called()

    def test_sinric_error_on_resend_is_said(self):
        phoneir.enable({"speaker_check": True, "speaker_code": "discrete"})
        clock = Clock()
        speaker = Speaker(clock, hits=(False,))
        api = FakeApi(speaker)
        world = FakeWorld(clock, speaker)
        n = {"posts": 0}

        def flaky(method, path, key, body, timeout):
            if method == "POST" and path.endswith(f"{SPK}/action"):
                n["posts"] += 1
                if n["posts"] == 2:
                    return 500, {"success": False}
            return api(method, path, key, body, timeout)
        with mock.patch.object(phoneir, "_read_var", return_value=KEY), \
                mock.patch.object(phoneir, "_request", side_effect=flaky), \
                mock.patch.object(phoneir, "WORLD", world):
            out = phoneir.plan("phone_scene", {"scene": "speaker", "state": "On"}).run()
        phoneir.disable()
        self.assertIn("again failed", out)
        self.assertIsInstance(out, str)
        self.assertNotIsInstance(out, ToolError)


if __name__ == "__main__":
    unittest.main()
