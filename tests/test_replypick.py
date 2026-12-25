"""jarvis.replypick (a reply matched to one of the choices a question listed, design note: "NBX YL" for "NBX-YL") and its wiring in app.py, tools._fuzzy_pick,
pccontrol._answer and profiles.parse_choice. Made-up names and a fake Claude client
only: no real model, no windows, media or volume."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import replypick as rp

NETS = ["NBX-YL", "NBX-Guest", "Home 5G"]
WIFI_Q = "Which network: NBX-YL, NBX-Guest, Home 5G?"
SPEAKERS = ["Voicemeeter Input", "Sound Slick IV headphones", "iFi HD+ speakers", "Line"]
SPEAKER_Q = "Which speaker: " + ", ".join(SPEAKERS) + "?"


class FakeClient:
    """messages.create returns `said`; records the requests."""

    def __init__(self, said="1", fail=False):
        self.said, self.fail, self.calls = said, fail, []
        self.messages = self

    def create(self, **req):
        self.calls.append(req)
        if self.fail:
            raise TimeoutError("slow")
        return SimpleNamespace(content=[SimpleNamespace(text=self.said)],
                               usage=SimpleNamespace(input_tokens=250, output_tokens=2,
                                                     cache_read_input_tokens=0,
                                                     cache_creation_input_tokens=0))


class Base(unittest.TestCase):
    def setUp(self):
        self._saved = (rp.ON, rp.AI, rp._client_fn, rp.MODEL, dict(rp._ex))
        self.charged = []
        rp._ex.clear()
        rp._ex.update(paused=lambda api: False,
                      charge=lambda usage, model, purpose: self.charged.append(purpose))
        rp.configure(enabled=True, ai=True, client=None, model="claude-haiku-5-5")

    def tearDown(self):
        rp.ON, rp.AI, rp._client_fn, rp.MODEL, ex = self._saved
        rp._ex.clear()
        rp._ex.update(ex)


class Local(Base):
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

    def test_off(self):
        rp.configure(enabled=False)
        self.assertIsNone(rp.local("NBX YL", None, NETS))
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "NBX YL"))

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


class Model(Base):
    def test_model_picks_from_the_list(self):
        fake = FakeClient("2")
        rp.configure(client=lambda: fake)
        got = rp.pick(WIFI_Q, NETS, "the office one")
        self.assertEqual(got, "NBX-Guest")
        self.assertEqual(rp.LAST["how"], "model")
        self.assertEqual(self.charged, ["reply pick"])
        self.assertGreater(rp.LAST["usd"], 0)
        self.assertLess(rp.LAST["usd"], 0.0001)            # ~ $0.00003 on Haiku
        req = fake.calls[0]
        self.assertEqual(req["max_tokens"], 8)
        self.assertEqual(req["thinking"], {"type": "disabled"})   # or it eats the 8 tokens
        self.assertIn("NBX-Guest", req["messages"][0]["content"])

    def test_model_may_only_pick_a_listed_choice(self):
        for said in ("0", "7", "none", "NBX-Secret"):
            with self.subTest(said=said):
                rp.configure(client=lambda: FakeClient(said))
                self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))

    def test_only_exactly_one_number_counts(self):
        # 2026-12-04 check, fault 2: a hedge is unclear, he is asked again.
        for said in ("1 or 2", "1, I think", "Option 2", "7", "unclear"):
            with self.subTest(said=said):
                rp.configure(client=lambda: FakeClient(said))
                self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))
                self.assertTrue(rp.LAST.get("ask_again"))
        for said in ("none", "0"):
            rp.configure(client=lambda: FakeClient(said))
            self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))
            self.assertFalse(rp.LAST.get("ask_again"))
        rp.configure(client=lambda: FakeClient(" 2. "))
        self.assertEqual(rp.pick(WIFI_Q, NETS, "the office one"), "NBX-Guest")

    def test_two_real_options_never_go_to_the_model(self):
        # 2026-12-04 check, fault 1: a tie or two hearings that disagree: asked again.
        fake = FakeClient("1")
        rp.configure(client=lambda: fake)
        for text, alt in (("NBX", None), ("NBX YL", "NBX Guest")):
            with self.subTest(text=text, alt=alt):
                self.assertIsNone(rp.pick(WIFI_Q, NETS, text, alt))
                self.assertTrue(rp.LAST["ask_again"])
        homes = ["Home WiFi", "Home 5G"]
        self.assertIsNone(rp.pick("Which network: Home WiFi, Home 5G?", homes, "home"))
        self.assertTrue(rp.LAST["ask_again"])
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.charged, [])

    def test_no_call_when_local_is_clear(self):
        fake = FakeClient("2")
        rp.configure(client=lambda: fake)
        self.assertEqual(rp.pick(WIFI_Q, NETS, "NBX YL"), "NBX-YL")
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.charged, [])

    def test_no_call_when_off_paused_missing_or_not_a_reply(self):
        fake = FakeClient("2")
        rp.configure(client=lambda: fake, ai=False)
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))
        rp.configure(client=lambda: fake)
        rp._ex["paused"] = lambda api: True
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))
        self.assertEqual(rp.LAST["why"], "paused")
        rp._ex["paused"] = lambda api: False
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "play something on Spotify"))
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one", ai=False))
        rp.configure(client=lambda: None)
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))
        self.assertEqual(fake.calls, [])

    def test_errors_are_quiet(self):
        rp.configure(client=lambda: FakeClient(fail=True))
        self.assertIsNone(rp.pick(WIFI_Q, NETS, "the office one"))
        self.assertIn("error", rp.LAST["why"])


class ToolsSide(Base):
    def test_wifi_fuzzy_pick_is_mains(self):
        # 2026-12-04 check, fault 3: Wi-Fi keeps main's own match. "home" with two
        # saved "Home ..." networks asks, never connects; replypick on or off alike.
        from jarvis import tools
        opts = {n: n for n in NETS}
        self.assertEqual(tools._fuzzy_pick("NBX YL", opts), "NBX-YL")
        two = {"Home WiFi": "Home WiFi", "Home 5G": "Home 5G"}
        for on in (True, False):
            rp.configure(enabled=on)
            self.assertIsNone(tools._fuzzy_pick("home", two))
            self.assertIsNone(tools._fuzzy_pick("home network", two))

    def test_profiles_parse_choice(self):
        from jarvis import profiles
        self.assertEqual(profiles.parse_choice("Ravi", ["Asha", "Ravi"]), ("name", "Ravi"))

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


class AppWiring(Base):
    def run_app(self, reply, question, request, answers, meta_unsure=False):
        from tests.test_followup import _jarvis, _run, _pending
        j = _jarvis(True)
        pending = _pending(request, question)
        with mock.patch("jarvis.brain.gaming", lambda: False):
            if meta_unsure:
                # _run passes its own meta; mark the wake unsure through a wrapper.
                orig = j._decide_and_act

                def unsure(text, hold, pend, entry, meta=None):
                    return orig(text, hold, pend, entry, dict(meta or {}, unsure=True))
                j._decide_and_act = unsure
            return _run(j, reply, pending, answers)

    def test_nbx_yl_is_read_with_the_request(self):
        want = ("wifi_connect", {"network": "NBX-YL"})
        calls, got, entry = self.run_app("NBX YL", WIFI_Q, "connect to the wifi",
                                         {"connect to the wifi NBX-YL": want})
        self.assertEqual(calls, [("connect to the wifi NBX-YL", False)])
        self.assertEqual(got, want)
        self.assertEqual(entry["followup"]["kind"], "option")
        self.assertEqual(entry["reply_pick"]["how"], "exact")

    def test_the_speaker_reply_is_read_with_the_request(self):
        said = "Change my speaker to SoundClick 4: Sound Slick IV headphones"
        want = ("audio_output", {"device": "Sound Slick IV headphones"})
        for reply in ("Sound Slick 4.", "Sounds like four.", "sound click four"):
            with self.subTest(reply=reply):
                calls, got, entry = self.run_app(reply, SPEAKER_Q,
                                                 "Change my speaker to SoundClick 4.",
                                                 {said: want})
                self.assertEqual(calls, [(said, False)])
                self.assertEqual(got, want)
                self.assertIn(entry["reply_pick"]["how"], ("part", "exact", "sound"))

    def test_model_step_in_the_app(self):
        fake = FakeClient("3")
        rp.configure(client=lambda: fake)
        want = ("wifi_connect", {"network": "Home 5G"})
        calls, got, entry = self.run_app("hum fight G", WIFI_Q, "connect to the wifi",
                                         {"connect to the wifi Home 5G": want})
        self.assertEqual(got, want)
        self.assertEqual(entry["reply_pick"]["how"], "model")
        self.assertEqual(len(fake.calls), 1)

    def test_tie_in_the_app_asks_again(self):
        fake = FakeClient("1")
        rp.configure(client=lambda: fake)
        calls, _, entry = self.run_app("NBX", WIFI_Q, "connect to the wifi", {})
        self.assertEqual(calls, [])                        # neither Claude nor a guess
        self.assertTrue(entry["reply_pick"]["ask_again"])
        self.assertEqual(fake.calls, [])

    def test_unsure_wake_never_pays(self):
        fake = FakeClient("3")
        rp.configure(client=lambda: fake)
        self.run_app("hum fight G", WIFI_Q, "connect to the wifi", {}, meta_unsure=True)
        self.assertEqual(fake.calls, [])

    def test_off_nothing_changes(self):
        from tests.test_followup import _jarvis, _run, _pending
        j = _jarvis(False)
        calls, _, entry = _run(j, "NBX YL", _pending("connect to the wifi", WIFI_Q), {})
        self.assertEqual(calls, [("NBX YL", True)])        # Claude, with the question
        self.assertNotIn("reply_pick", entry)

    def test_module_question_gets_the_choice(self):
        from tests.test_followup import _jarvis
        j = _jarvis(True)
        seen = []

        def on_answer(text):
            seen.append(text)
            return "Switched to NBX-YL." if text == "NBX-YL" else None
        pending = {"question": WIFI_Q, "request": "connect to the wifi",
                   "on_answer": on_answer, "at": time.monotonic(), "rounds": 1}
        entry = {}
        with mock.patch.object(j, "_flash", lambda *a, **k: None):
            took = j._answer_module("N B X why L", pending, entry, {"alt": None})
        self.assertTrue(took)
        self.assertEqual(seen, ["N B X why L", "NBX-YL"])
        self.assertEqual(entry["outcome"], "done: Switched to NBX-YL.")


class FillChoice(unittest.TestCase):
    def test_forms(self):
        from jarvis import followup
        self.assertEqual(followup.fill_choice("connect to the wifi", "NBX-YL"),
                         "connect to the wifi NBX-YL")
        self.assertEqual(followup.fill_choice("Switch the input to-", "HDMI 1"),
                         "Switch the input to HDMI 1")
        self.assertEqual(followup.fill_choice("change my speakers", "Room speakers"),
                         "change my speakers Room speakers")
        self.assertEqual(followup.fill_choice("connect me", "NBX-YL"), "connect me: NBX-YL")
        self.assertIsNone(followup.fill_choice("", "NBX-YL"))


if __name__ == "__main__":
    unittest.main()
