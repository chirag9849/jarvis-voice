"""jarvis.phoneir "make sure" for the speaker (speaker_check). Fakes only: a fake Sinric
request function, a fake speaker that toggles on each IR code that reaches it, a fake
Windows output list and a fake clock. Never the network, his phone or his speaker.

The check runs in the background (2026-12-25): the fake world keeps it, and run_plan runs
it right after the command, so `out` is the command's answer plus how the check ended."""
import threading
import time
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
        self.told = []
        self.jobs = []
        self.in_use = 0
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

    def cancelled(self, job):
        return self.stop_at is not None and self.clock.t >= self.stop_at

    def heard_stop(self, job):
        return False

    def done(self, job):
        pass

    def spawn(self, fn):
        self.jobs.append(fn)

    def box_taken(self):
        if self.in_use:
            self.in_use -= 1
            return True
        return False

    def tell(self, text):
        self.told.append(text)

    def run_checks(self):
        ended = []
        while self.jobs:
            ended.append(self.jobs.pop(0)())
        return " ".join(e for e in ended if e)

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

    def order(self, scene, state="On"):
        """The command alone: its check waits in world.jobs."""
        return phoneir.plan("phone_scene", {"scene": scene, "state": state}).run()

    def run_plan(self, scene, state="On"):
        out = self.order(scene, state)
        return f"{out} {self.world.run_checks()}".strip()

    def speaker_posts(self):
        return [c for c in self.api.calls if c == ("POST", f"/devices/{SPK}/action")]


class PresentTests(unittest.TestCase):
    def test_reads_windows_list_and_skips_the_hands_free_twin(self):
        self.assertTrue(pcaudio.speaker_present("Sound Slick", names=lambda: [NAME]))
        self.assertTrue(pcaudio.speaker_present("sound slick", names=lambda: [TWIN, NAME]))
        self.assertFalse(pcaudio.speaker_present("Sound Slick", names=lambda: [TWIN]))
        self.assertFalse(pcaudio.speaker_present("Sound Slick",
                                                 names=lambda: ["Speakers (Realtek)"]))

    def test_only_an_active_endpoint_counts_as_on(self):
        # Audit 2026-12-04: Windows lists his paired speaker while it is off.
        for state, on in (("Active", True), ("Unplugged", False), ("NotPresent", False),
                          ("Disabled", False), ("Unknown", False)):
            got = pcaudio.speaker_present(
                "Sound Slick", states=lambda st=state: [("Speakers (Realtek)", "Active"),
                                                       (NAME, st)])
            self.assertIs(got, on, state)

    def test_the_report_names_the_device_and_its_state(self):
        self.assertEqual(pcaudio.speaker_report("Sound Slick",
                                                states=lambda: [(NAME, "Unplugged")]),
                         f"{NAME} (Unplugged)")
        self.assertEqual(pcaudio.speaker_report("Sound Slick", states=lambda: []),
                         "no device matches")

    def test_cant_tell(self):
        def broken():
            raise OSError("COM")
        self.assertIsNone(pcaudio.speaker_present("Sound Slick", names=broken))
        self.assertIsNone(pcaudio.speaker_present("Sound Slick", names=lambda: []))
        self.assertIsNone(pcaudio.speaker_present("", names=lambda: [NAME]))


class OnFirstTime(Base):
    def test_popcorn_comes_on_first_time(self):
        out = self.run_plan("popcorn")
        self.assertEqual(out, "Told your phone to turn the projector and speaker on. "
                              "Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)
        self.assertEqual(self.world.told, [])            # success: nothing more in the box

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
        self.assertEqual(out, "Told your phone to turn the projector and speaker on. "
                              "Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertTrue(self.speaker.on)

    def test_jukebox_second_try(self):
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 2)


class NeverOn(Base):
    CFG = {"speaker_check": True, "speaker_code": "discrete"}
    SPEAKER = {"hits": (False, False, False, False)}

    def test_never_comes_on(self):
        out = self.run_plan("popcorn")
        failed = ("Speaker did not come on after 3 tries. The phone's signal may not be "
                  "reaching it.")
        self.assertEqual(out, f"Told your phone to turn the projector and speaker on. "
                              f"{failed}")
        self.assertEqual(self.world.told, [failed])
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
        self.assertEqual(out, "Told your phone to turn the projector and speaker off. "
                              "Speaker is off.")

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
        self.assertEqual(self.world.told, [])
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
        self.assertEqual(self.world.told, [])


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
    it joined the phone instead). Windows can't tell this from "the press was missed".
    With retoggles 0 the toggle goes once ("could not confirm"); with the default 2 the
    two extra presses cancel out, so it ends ON, and the box says it may be linked
    elsewhere (residual risk, written in the 4 Dec wave3 report)."""

    def test_toggle_sent_once_with_retoggles_off(self):
        phoneir.enable({"speaker_check": True, "speaker_retoggles": 0})
        self.speaker.hits = [True, True, True]
        self.speaker.connect_s = 10_000.0
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Could not confirm the speaker came on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)

    def test_default_even_presses_end_where_they_began(self):
        self.speaker.hits = [True, True, True]
        self.speaker.connect_s = 10_000.0
        out = self.run_plan("speaker")
        self.assertEqual(len(self.speaker_posts()), 3)
        self.assertTrue(self.speaker.on)
        self.assertIn("after 3 presses", out)
        self.assertIn("linked to another device", out)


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
        # retoggles 0 = the 4 Dec behaviour, kept as a setting.
        phoneir.enable({"speaker_check": True, "speaker_retoggles": 0})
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


class ToggleRepress(Base):
    """Audit M2 (4 Dec): his "up to 2 more times" for the TOGGLE code, only when a press
    cannot switch a working speaker off."""

    def proj_posts(self):
        return [c for c in self.api.calls if c == ("POST", f"/devices/{PROJ}/action")]

    def test_defaults(self):
        self.assertEqual(phoneir.DEFAULTS["speaker_retoggles"], 2)
        self.assertEqual(phoneir.DEFAULTS["speaker_code"], "toggle")
        self.assertGreaterEqual(phoneir.DEFAULTS["speaker_boot_s"], 10.0)

    def test_popcorn_missed_first_press_comes_on_with_the_second(self):
        self.speaker.hits = [False, True]
        out = self.run_plan("popcorn")
        self.assertEqual(out, "Told your phone to turn the projector and speaker on. "
                              "Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertEqual(len(self.proj_posts()), 1)          # projector never again
        self.assertTrue(self.speaker.on)

    def test_jukebox_two_misses_then_on(self):
        self.speaker.hits = [False, False, True]
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 3)

    def test_never_more_than_two_extra_presses(self):
        self.speaker.hits = [False] * 10
        out = self.run_plan("popcorn")
        self.assertEqual(len(self.speaker_posts()), 3)
        self.assertEqual(len(self.proj_posts()), 1)
        self.assertIn("after 3 presses", out)
        self.assertFalse(self.speaker.on)

    def test_retoggles_setting(self):
        phoneir.enable({"speaker_check": True, "speaker_retoggles": 1})
        self.speaker.hits = [False] * 10
        out = self.run_plan("speaker")
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertIn("after 2 presses", out)

    def test_presses_are_spaced_by_the_boot_time(self):
        # A short wait must not bring the second toggle sooner than the boot time.
        phoneir.enable({"speaker_check": True, "speaker_wait_s": 3.0,
                        "speaker_boot_s": 15.0})
        times = []
        orig = self.api.__call__

        def api(method, path, key, body, timeout):
            if method == "POST" and path == f"/devices/{SPK}/action":
                times.append(self.clock.t)
            return orig(method, path, key, body, timeout)
        with mock.patch.object(phoneir, "_request", side_effect=api):
            self.speaker.hits = [False] * 10
            self.run_plan("speaker")
        self.assertEqual(len(times), 3)
        for a, b in zip(times, times[1:]):
            self.assertGreaterEqual(b - a, 15.0)

    def test_popcorn_first_gap_counts_the_phone_hold(self):
        # In popcorn the phone fires the speaker ~4.5 s after Jarvis sends it: the second
        # press comes at least hold + boot after the first.
        phoneir.enable({"speaker_check": True, "speaker_wait_s": 3.0,
                        "speaker_boot_s": 15.0})
        times = []
        orig = self.api.__call__

        def api(method, path, key, body, timeout):
            if method == "POST" and path == f"/devices/{SPK}/action":
                times.append(self.clock.t)
            return orig(method, path, key, body, timeout)
        with mock.patch.object(phoneir, "_request", side_effect=api):
            self.speaker.hits = [False, True]
            self.speaker.fire_delay_s = 4.5
            self.run_plan("popcorn")
        self.assertEqual(len(times), 2)
        self.assertGreaterEqual(times[1] - times[0], 4.5 + 15.0)

    def test_slow_speaker_inside_boot_time_never_toggled_off(self):
        # It came on with the first press but Bluetooth shows it only after 17 s; a wait
        # of 5 s alone would have pressed again at 5 s and turned it OFF.
        phoneir.enable({"speaker_check": True, "speaker_wait_s": 5.0,
                        "speaker_boot_s": 18.0})
        self.speaker.connect_s = 17.0
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Speaker is on."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)

    def test_unknown_to_windows_mid_check_never_repressed(self):
        # Windows knew it at the start (so the first press went), then can't say: no
        # second toggle, and the box says why.
        self.speaker.hits = [False, True]
        calls = {"n": 0}

        def known(name):
            calls["n"] += 1
            return True if calls["n"] == 1 else None
        self.world.known = known
        out = self.run_plan("speaker")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertIn("didn't press its power again", out)

    def test_known_check_error_never_repressed(self):
        self.speaker.hits = [False, True]
        calls = {"n": 0}

        def known(name):
            calls["n"] += 1
            if calls["n"] > 1:
                raise OSError("COM")
            return True
        self.world.known = known
        out = self.run_plan("popcorn")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertIn("didn't press its power again", out)

    def test_a_cant_tell_look_mid_wait_stops_the_presses(self):
        # One unreadable look during the wait = not "absent the whole wait": no resend.
        self.speaker.hits = [False, True]
        orig = self.world.sleep
        state = {"done": False}

        def sleep(s):
            orig(s)
            if not state["done"] and self.clock.t > 1010:
                state["done"] = True
                self.world.busy = "Zoom"
        self.world.sleep = sleep
        out = self.run_plan("speaker")
        self.assertEqual(out, "Told your phone to turn the speaker on.")
        self.assertEqual(len(self.speaker_posts()), 1)

    def test_terminate_during_the_second_wait(self):
        self.speaker.hits = [False, False, True]
        self.world.stop_at = 1000.0 + 30.0
        out = self.run_plan("speaker")
        self.assertTrue(out.endswith("Stopped checking the speaker."), out)
        self.assertEqual(len(self.speaker_posts()), 2)

    def test_off_still_listed_is_pressed_again(self):
        self.speaker.on, self.speaker.listed_from = True, 0.0
        self.speaker.hits = [False, True]
        out = self.run_plan("speaker", "Off")
        self.assertTrue(out.endswith("Speaker is off."), out)
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertFalse(self.speaker.on)

    def test_off_slow_to_leave_the_list_not_toggled_back_on(self):
        # It went off with the first press but Windows drops it only after 12 s.
        self.speaker.on, self.speaker.listed_from = True, 0.0
        self.speaker.drop_s = 12.0
        out = self.run_plan("speaker", "Off")
        self.assertTrue(out.endswith("Speaker is off."), out)
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertFalse(self.speaker.on)

    def test_projector_alone_is_never_checked_or_repeated(self):
        out = self.run_plan("projector")
        self.assertEqual(out, "Told your phone to turn the projector on.")
        self.assertEqual(len(self.proj_posts()), 1)
        self.assertEqual(self.speaker_posts(), [])
        self.assertEqual(self.world.told, [])


class Background(Base):
    """2026-12-25: the command ends once the presses are sent; the check runs after."""
    SPEAKER = {"hits": (False, True, True, True)}

    def during(self, at, fn):
        """Run fn once, `at` seconds in, from inside the check's own wait."""
        orig, done = self.world.sleep, []

        def sleep(s):
            orig(s)
            if not done and self.clock.t >= 1000.0 + at:
                done.append(True)
                fn()
        self.world.sleep = sleep

    def test_the_command_does_not_wait(self):
        out = self.order("popcorn")
        self.assertEqual(out, "Told your phone to turn the projector and speaker on.")
        self.assertAlmostEqual(self.clock.t - 1000.0, 1.5)      # only the split gap
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertEqual(len(self.world.jobs), 1)

    def test_a_repeat_never_toggles_a_press_still_on_its_way(self):
        self.speaker.hits = [True, True]
        self.order("popcorn")
        for scene in ("popcorn", "speaker", "popcorn"):
            self.assertIn("still checking", self.order(scene))
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertEqual(len(self.world.jobs), 1)               # one check, not four
        self.assertEqual(self.world.run_checks(), "Speaker is on.")
        self.assertTrue(self.speaker.on)

    def test_a_newer_order_ends_the_older_checks_presses(self):
        self.speaker.hits = [False] * 10
        self.order("speaker")
        self.during(5, lambda: self.order("speaker", "Off"))    # every press is missed
        self.world.run_checks()
        self.world.run_checks()
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertEqual(self.world.told, [])

    def off_right_after_on(self, scene):
        self.speaker.hits, self.speaker.connect_s = [True, True], 8.0
        self.order(scene)
        said = []
        self.during(3, lambda: said.append(self.order(scene, "Off")))
        self.world.run_checks()
        self.world.run_checks()
        self.assertIn("still switching", said[0])
        self.assertEqual(len(self.speaker_posts()), 2)
        self.assertFalse(self.speaker.on)
        self.assertEqual(self.world.told, [])

    def test_jukebox_off_right_after_on_presses_once_it_is_up(self):
        self.off_right_after_on("speaker")

    def test_popcorn_off_right_after_on_presses_once_it_is_up(self):
        self.off_right_after_on("popcorn")

    def test_on_off_on_while_connecting_sends_one_press(self):
        self.speaker.hits, self.speaker.connect_s = [True, True], 8.0
        self.order("speaker")
        self.during(3, lambda: (self.order("speaker", "Off"), self.order("speaker")))
        self.world.run_checks()
        self.world.run_checks()
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertTrue(self.speaker.on)

    def test_a_newer_unchecked_scene_ends_it_too(self):
        self.speaker.hits = [False] * 10
        self.order("speaker")
        phoneir._new_order(None)
        self.world.run_checks()
        self.assertEqual(len(self.speaker_posts()), 1)

    def test_the_projector_alone_leaves_the_check_running(self):
        self.order("speaker")
        self.order("projector", "Off")
        self.assertEqual(self.world.run_checks(), "Speaker is on.")
        self.assertEqual(len(self.speaker_posts()), 2)

    def test_after_a_finished_check_a_new_order_sends_again(self):
        self.speaker.hits = [False] * 10
        self.run_plan("speaker")
        self.order("speaker")
        self.assertEqual(len(self.speaker_posts()), 4)

    def test_shut_down_stops_it(self):
        self.order("speaker")
        self.during(5, phoneir.stop)
        self.assertEqual(self.world.run_checks(), "")
        self.assertEqual(len(self.speaker_posts()), 1)
        self.assertLess(self.clock.t - 1000.0, 7.0)
        self.assertEqual(self.world.told, [])

    def test_failure_waits_for_the_box_and_is_dropped_after_a_newer_order(self):
        phoneir.enable({"speaker_check": True, "speaker_retoggles": 0})
        self.order("speaker")
        self.world.in_use = 5
        self.during(20.5, lambda: self.order("speaker", "Off"))
        self.world.run_checks()
        self.assertEqual(self.world.told, [])


class StopSignals(unittest.TestCase):
    """The real World's "terminate": app flags and listener, all fakes."""

    def setUp(self):
        self.hooks = mock.Mock()
        self.hooks.cancelled.return_value = False
        self.hooks.app._gen, self.hooks.app._cmd_gen = 3, None
        self.lis = self.hooks.app.listener
        self.lis.idle_stop, self.lis._partial, self.lis.stop_word = None, "", "terminate"
        p = mock.patch.object(phoneir, "_hooks", self.hooks)
        p.start()
        self.addCleanup(p.stop)
        self.job = phoneir._Check(True, 0.0)

    def test_a_second_hey_jarvis_is_not_a_stop_even_after_its_command(self):
        self.assertFalse(phoneir._gone(self.job))
        self.hooks.app._gen = 8                       # restart_for_wake, then the flag
        self.hooks.cancelled.return_value = True
        for _ in range(3):                            # _cmd_gen is None, the flag stays
            self.assertFalse(phoneir._gone(self.job))
        self.hooks.cancelled.return_value = False     # the next command clears it
        self.assertFalse(phoneir._gone(self.job))
        self.hooks.cancelled.return_value = True      # "terminate"
        self.assertTrue(phoneir._gone(self.job))

    def test_replaced_while_sending_and_terminate_while_sending(self):
        self.hooks.cancelled.return_value = True
        self.hooks.app._gen, self.hooks.app._cmd_gen = 8, 7      # replaced
        self.assertFalse(phoneir._gone(phoneir._Check(True, 0.0)))
        self.hooks.app._gen, self.hooks.app._cmd_gen = 3, 7      # his own "terminate"
        self.assertTrue(phoneir._gone(phoneir._Check(True, 0.0)))

    def test_terminate_while_idle(self):
        self.assertFalse(phoneir._gone(self.job))
        self.lis.idle_stop()
        self.assertTrue(phoneir._gone(self.job))

    def test_hey_jarvis_terminate(self):
        self.lis._partial = "open youtube"
        self.assertFalse(phoneir._gone(self.job))
        self.lis._partial = "hey jarvis terminate"
        self.assertTrue(phoneir._gone(self.job))

    def test_the_countdowns_slot_is_left_alone_and_ours_is_let_go(self):
        other = object()
        self.lis.idle_stop = other
        phoneir._gone(self.job)
        phoneir.WORLD.done(self.job)
        self.assertIs(self.lis.idle_stop, other)
        self.lis.idle_stop = None
        phoneir._gone(self.job)
        phoneir.WORLD.done(self.job)
        self.assertIsNone(self.lis.idle_stop)


class RealThreads(unittest.TestCase):
    def test_never_two_checks_at_once(self):
        running, most = [], []

        def make_sure(job):
            running.append(job)
            most.append(len(running))
            while not job.over and job.want:
                time.sleep(0.005)
            running.remove(job)
            return ""
        with mock.patch.object(phoneir, "_make_sure", side_effect=make_sure), \
                mock.patch.object(phoneir, "_hooks", None):
            phoneir._start_check(True)
            phoneir._new_order(False)
            phoneir._start_check(False)
            for t in threading.enumerate():
                if t.name == "jarvis-speaker-check":
                    t.join(2.0)
                    self.assertFalse(t.is_alive())
        self.assertEqual(max(most), 1)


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
            phoneir.plan("phone_scene", {"scene": "speaker", "state": "On"}).run()
            out = world.run_checks()
        phoneir.disable()
        self.assertIn("again failed", out)
        self.assertEqual(world.told, [out])
        self.assertIsInstance(out, str)
        self.assertNotIsInstance(out, ToolError)


if __name__ == "__main__":
    unittest.main()
