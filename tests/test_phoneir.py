"""jarvis.phoneir: phone scenes through Sinric Pro. Fakes only: never the real API,
never the network, never his environment variable, never his projector."""
import json
import unittest
from unittest import mock

from jarvis import phoneir
from jarvis.tools import ToolError

KEY = "test-key-123"
DEVICES = {"success": True, "devices": [
    {"id": "6650aaaa0000000000000001", "name": "Projector"},
    {"id": "6650aaaa0000000000000002", "name": "Speaker"},
    {"id": "6650aaaa0000000000000003", "name": "Cinema"},
]}
OK = {"success": True, "message": "OK. Your message has been queued for processing."}


class FakeApi:
    def __init__(self, devices=DEVICES, action=(200, OK), list_status=200, online=True):
        self.calls = []
        self.devices, self.action, self.list_status = devices, action, list_status
        self.online = online

    def __call__(self, method, path, key, body, timeout):
        self.calls.append((method, path, key, body))
        if method == "GET" and path == "/devices":
            return self.list_status, self.devices
        if method == "GET" and path.startswith("/devices/"):
            return 200, {"success": True, "device": {"name": "x", "isOnline": self.online}}
        if method == "POST" and path.endswith("/action"):
            return self.action
        return 404, None


class Base(unittest.TestCase):
    def setUp(self):
        # speaker_check is on by default since 2026-12-04 and reads Windows' real output
        # list; these tests are about the old path, so it stays off here. The check has
        # its own fake-only tests in tests/test_phoneir_sure.py.
        phoneir.enable({"speaker_check": False})
        self.var = mock.patch.object(phoneir, "_read_var", return_value=KEY)
        self.var.start()
        self.api = FakeApi()
        self.req = mock.patch.object(phoneir, "_request", side_effect=self.api)
        self.req.start()

    def tearDown(self):
        self.req.stop()
        self.var.stop()
        phoneir.disable()


class WordsTests(Base):
    def test_popcorn_on(self):
        for t in ["Open popcorn.", "Jarvis, open popcorn please", "popcorn mode",
                  "turn on the projector and speaker", "start popcorn",
                  "open popcorn on my phone", "projector and speaker on"]:
            self.assertEqual(phoneir.match(t), ("phone_scene", {"scene": "popcorn",
                                                                "state": "On"}), t)

    def test_popcorn_off(self):
        for t in ["close popcorn", "turn off the projector and the speaker",
                  "popcorn off", "stop popcorn"]:
            self.assertEqual(phoneir.match(t), ("phone_scene", {"scene": "popcorn",
                                                                "state": "Off"}), t)

    def test_one_device(self):
        cases = {"turn on the projector": ("projector", "On"),
                 "projector off": ("projector", "Off"),
                 "switch on the speaker": ("speaker", "On"),
                 "turn off the speakers": ("speaker", "Off"),
                 "open jukebox": ("speaker", "On")}
        for t, (scene, state) in cases.items():
            self.assertEqual(phoneir.match(t), ("phone_scene", {"scene": scene,
                                                                "state": state}), t)

    def test_not_requests(self):
        for t in ["I love popcorn", "the popcorn was great", "popcorn", "projector",
                  "where is the projector", "open youtube", "buy popcorn",
                  "the speaker was boring", "move this to the projector"]:
            self.assertIsNone(phoneir.match(t), t)

    def test_cinema_is_the_projector_only(self):
        # 2026-11-23 "Turn on cinema." was dropped; 2026-11-25 "Open Cinema." looked for
        # a file called Cinema. Owner 11:55: cinema = projector, popcorn = both,
        # jukebox = speaker.
        on = ("phone_scene", {"scene": "projector", "state": "On"})
        off = ("phone_scene", {"scene": "projector", "state": "Off"})
        self.assertEqual(phoneir.match("open jukebox"),
                         ("phone_scene", {"scene": "speaker", "state": "On"}))
        self.assertEqual(phoneir.match("close jukebox"),
                         ("phone_scene", {"scene": "speaker", "state": "Off"}))
        self.assertEqual(phoneir.match("Open Cinema.", "Open cinema."), on)
        self.assertEqual(phoneir.match("Turn on cinema.", "Turn on cinema."), on)
        self.assertEqual(phoneir.match("cinema mode"), on)
        self.assertEqual(phoneir.match("close cinema"), off)
        for t in ["we went to the cinema", "open the cinema folder", "cinema"]:
            self.assertIsNone(phoneir.match(t), t)

    def test_request_then_talk(self):
        # 2026-11-25 11:49: "Open popcorn. So I don't click there." went to Claude.
        on = ("phone_scene", {"scene": "popcorn", "state": "On"})
        self.assertEqual(phoneir.match("Open popcorn. So I don't click there.",
                                       "Open popcorn"), on)
        self.assertEqual(phoneir.match("Open popcorn. So I don't click there."), on)
        # The second hearing must ask the same.
        self.assertIsNone(phoneir.match("Open popcorn. So I don't click there.",
                                        "Open the corn"))
        self.assertIsNone(phoneir.match("I love popcorn. Open it later."))

    def test_off_until_enabled(self):
        phoneir.disable()
        self.assertIsNone(phoneir.match("open popcorn"))

    def test_one_hearing_holds_it_back(self):
        for held in ("close popcorn when this ends", "don't close popcorn",
                     "should I close popcorn", "close popcorn later"):
            for pair in (("Close popcorn.", held), (held, "Close popcorn.")):
                self.assertIsNone(phoneir.match(*pair), pair)
        self.assertIsNotNone(phoneir.match("Close popcorn.", "close popcorn now"))

    def test_other_hearing_must_agree(self):
        self.assertIsNone(phoneir.match("open popcorn", "oh pen pop corner in the movie tonight"))
        self.assertIsNotNone(phoneir.match("open popcorn", "open pop corn"))
        self.assertIsNotNone(phoneir.match("open popcorn", "Open popcorn."))


class SinricTests(Base):
    def test_popcorn_is_projector_then_speaker(self):
        # 2026-11-24: the combined device missed the speaker every time (21-23 Nov).
        with mock.patch.object(phoneir.time, "sleep") as slept:
            out = phoneir.plan("phone_scene", {"scene": "popcorn", "state": "On"}).run()
        self.assertEqual(out, "Told your phone to turn the projector and speaker on.")
        posts = [c[1] for c in self.api.calls if c[0] == "POST"]
        self.assertEqual(posts, ["/devices/6650aaaa0000000000000001/action",
                                 "/devices/6650aaaa0000000000000002/action"])
        slept.assert_called_once_with(1.5)

    def test_popcorn_offline_phone_still_says_so(self):
        self.api.online = False
        with mock.patch.object(phoneir.time, "sleep"):
            with self.assertRaises(ToolError):
                phoneir.plan("phone_scene", {"scene": "popcorn", "state": "Off"}).run()
        self.assertFalse([c for c in self.api.calls if c[0] == "POST"])

    def test_popcorn_turns_cinema_on(self):
        phoneir.enable({"popcorn_split": False, "speaker_check": False})          # the old way, still possible
        p = phoneir.plan("phone_scene", {"scene": "popcorn", "state": "On"})
        self.assertIn("projector and speaker on", p.label)
        self.assertIn("turn the projector and speaker on", p.run())
        method, path, key, body = self.api.calls[-1]
        self.assertEqual((method, path, key), ("POST", "/devices/6650aaaa0000000000000003/action", KEY))
        self.assertEqual(body["type"], "request")
        self.assertEqual(body["action"], "setPowerState")
        self.assertIsInstance(body["value"], str)
        self.assertEqual(json.loads(body["value"]), {"state": "On"})

    def test_off_and_single_devices(self):
        phoneir.run_scene("projector", "Off")
        _, path, _, body = self.api.calls[-1]
        self.assertTrue(path.startswith("/devices/6650aaaa0000000000000001/"))
        self.assertEqual(json.loads(body["value"]), {"state": "Off"})
        phoneir.run_scene("speaker", "On")
        self.assertIn("0002", self.api.calls[-1][1])

    def test_device_list_read_once(self):
        phoneir.run_scene("popcorn")
        phoneir.run_scene("projector")
        gets = [c for c in self.api.calls if c[0] == "GET" and c[1] == "/devices"]
        self.assertEqual(len(gets), 1)

    def test_ids_from_config_skip_the_list(self):
        phoneir.enable({"devices": {"popcorn": "abcdef123456"}, "speaker_check": False})
        phoneir.run_scene("popcorn")
        self.assertEqual([c[1] for c in self.api.calls],
                         ["/devices/abcdef123456", "/devices/abcdef123456/action"])

    def test_offline_phone_is_said_and_nothing_sent(self):
        self.api.online = False
        with self.assertRaises(ToolError) as e:
            phoneir.run_scene("popcorn")
        self.assertIn("Save and connect", str(e.exception))
        self.assertFalse([c for c in self.api.calls if c[0] == "POST"])

    def test_other_names_work(self):
        self.api.devices = {"success": True, "devices": [
            {"_id": "6650aaaa0000000000000009", "name": "Popcorn"}]}
        phoneir.run_scene("popcorn")
        self.assertIn("0009", self.api.calls[-1][1])

    def test_missing_device(self):
        self.api.devices = {"success": True, "devices": [{"id": "x" * 24, "name": "Lamp"}]}
        with self.assertRaises(ToolError) as e:
            phoneir.run_scene("popcorn")
        self.assertIn("cinema", str(e.exception))

    def test_no_key(self):
        with mock.patch.object(phoneir, "_read_var", return_value=""):
            with self.assertRaises(ToolError) as e:
                phoneir.run_scene("popcorn")
        self.assertIn("PHONE_SETUP", str(e.exception))
        self.assertEqual(self.api.calls, [])

    def test_bad_key(self):
        self.api.list_status = 401
        self.api.devices = {"success": False}
        with self.assertRaises(ToolError) as e:
            phoneir.run_scene("popcorn")
        self.assertIn("refused", str(e.exception))

    def test_not_taken(self):
        self.api.action = (500, {"success": False, "message": "nope"})
        with self.assertRaises(ToolError) as e:
            phoneir.run_scene("popcorn")
        self.assertEqual(str(e.exception), "Sinric Pro didn't take it.")   # the 500 is logged

    def test_network_down_never_logs_the_key(self):
        self.req.stop()
        with mock.patch.object(phoneir, "_request", side_effect=OSError("down " + KEY)):
            with self.assertLogs("jarvis.phoneir", "INFO") as logs:
                with self.assertRaises(ToolError):
                    phoneir.run_scene("popcorn")
        self.req.start()
        self.assertNotIn(KEY, "\n".join(logs.output))

    def test_key_never_logged_on_success(self):
        with self.assertLogs("jarvis.phoneir", "INFO") as logs:
            phoneir.run_scene("popcorn")
        self.assertNotIn(KEY, "\n".join(logs.output))

    def test_unknown_scene(self):
        with self.assertRaises(ToolError):
            phoneir.plan("phone_scene", {"scene": "rm -rf"})

    def test_request_goes_only_to_sinric(self):
        self.req.stop()
        sent = {}

        def fake(method, url, headers=None, data=None, timeout=None):
            sent.update(method=method, url=url, headers=headers, data=data)
            r = mock.Mock(status_code=200)
            r.json.return_value = OK
            return r
        with mock.patch("requests.request", side_effect=fake):
            phoneir._request("POST", "/devices/abc/action", KEY, {"a": 1}, 5)
        self.req.start()
        self.assertTrue(sent["url"].startswith("https://api.sinric.pro/api/v1/"))
        self.assertEqual(sent["headers"]["X-SINRIC-API-KEY"], KEY)
        self.assertNotIn(KEY, sent["url"])


class HeldBack(unittest.TestCase):
    def test_the_rest_or_the_other_hearing_holds_it(self):
        phoneir.enable({"speaker_check": False})
        self.addCleanup(phoneir.disable)
        off = ("phone_scene", {"scene": "popcorn", "state": "Off"})
        self.assertEqual(phoneir.match("Close popcorn.", "close popcorn"), off)
        self.assertEqual(phoneir.match("Close popcorn. So I don't click there."), off)
        for text, alt in (("Close popcorn. No, don't.", None), ("Close popcorn. In ten minutes.", None),
                          ("Close popcorn. When I fall asleep.", None),
                          ("Close popcorn.", "Please don't close popcorn."),
                          ("Close popcorn.", "Hey Jarvis, don't"), ("Close popcorn.", "Popcorn band mat karo"),
                          ("Close popcorn.", "Close popcorn in ten minutes")):
            self.assertIsNone(phoneir.match(text, alt), (text, alt))


class RouterTests(unittest.TestCase):
    """Modules before phoneir in extras.MODULES must leave the scene words alone."""

    def test_pccontrol_leaves_the_scene_words(self):
        from jarvis import extras, pccontrol
        self.assertLess(extras.MODULES.index("pccontrol"), extras.MODULES.index("phoneir"))
        pccontrol.enable({})
        try:
            for t in ["open popcorn", "turn on the projector and speaker",
                      "turn on the projector", "start the projector", "projector on",
                      "turn off the speaker", "close popcorn"]:
                self.assertIsNone(pccontrol.match(t, None), t)
        finally:
            pccontrol.disable()

    def test_fixed_commands_leave_them(self):
        from jarvis import commands
        for t in ["open popcorn", "close popcorn", "turn off the projector",
                  "turn on the speaker"]:
            got = commands.match(t)
            self.assertFalse(got and got[0] in ("jarvis_shutdown", "media"), (t, got))


if __name__ == "__main__":
    unittest.main()
