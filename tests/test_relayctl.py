"""Relay by voice (Relay v4, 2026-11-28): "pause Relay", "pause the model suggestions for an
hour", "resume Relay", "shut down Relay", "turn off the Relay chip", "start Relay", "is Relay
on", plus the backup brain's port move (8765 is the Relay server's, 8775 is the backup's).

Fakes only: a fake Relay server on a random local port (real HTTP, no real Relay), a fake
process table and kill, a fake launcher. No real process is listed, killed or started, no
shortcut is opened, no Claude call. Run 3 times (a design rule)."""
import json
import os
import socket
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, cloud_brain, commands, config, credit, idlereplay, phrase_learn
from jarvis import relayctl, whisper_tune
from jarvis.tools import SPEC_BY_NAME, Plan, Tools, ToolError, validate

TOOL = relayctl.TOOL


def rc(action, **kw):
    return TOOL, dict({"action": action}, **kw)


# ---- what he says ----------------------------------------------------------------------

PHRASES = [
    ("pause Relay", rc("pause")),
    ("Pause relay.", rc("pause")),
    ("pause the Relay chip", rc("pause")),
    ("pause the model suggestions for an hour", rc("pause", minutes=60)),
    ("pause Relay for half an hour", rc("pause", minutes=30)),
    ("pause relay for 20 minutes", rc("pause", minutes=20)),
    ("pause relay for two hours", rc("pause", minutes=120)),
    ("pause relay for an hour and a half", rc("pause", minutes=90)),
    ("Hey Jarvis, pause Relay for 15 minutes please", rc("pause", minutes=15)),
    ("could you pause Relay for now", rc("pause")),
    ("resume Relay", rc("resume")),
    ("unpause relay", rc("resume")),
    ("turn Relay back on", rc("resume")),
    ("resume the model suggestions", rc("resume")),
    ("shut down Relay", rc("stop")),
    ("Shut down relay.", rc("stop")),
    ("turn off the Relay chip", rc("stop")),
    ("turn off Relay", rc("stop")),
    ("turn relay off", rc("stop")),
    ("switch off the model suggestions", rc("stop")),
    ("stop Relay", rc("stop")),
    ("close the Relay desk helper", rc("stop")),
    ("turn off Relay for an hour", rc("pause", minutes=60)),
    ("start Relay", rc("start")),
    ("turn on Relay", rc("start")),
    ("turn relay on", rc("start")),
    ("open Relay", rc("start")),
    ("is Relay on", rc("status")),
    ("Is Relay on?", rc("status")),
    ("is the relay chip running", rc("status")),
    ("is relay paused", rc("status")),
    ("Relay status", rc("status")),
    ("is the model suggestion thing on", None),         # too loose: not Relay by name
]

NOT_RELAY = [
    "pause", "stop", "shut down", "shut down Jarvis", "shut down the computer",
    "relay the message to Mom", "is relay a good name for it", "stop the relay race",
    "start the relay race", "play relay by The Who", "pause the video",
    "I'll pause Relay later when I get home and then we will check the server logs",
    "remember that the relay is in the garage", "open Spotify",
]


class ParseTest(unittest.TestCase):
    def test_his_phrases(self):
        for said, want in PHRASES:
            self.assertEqual(relayctl.parse(said), want, said)

    def test_other_words_are_not_relay(self):
        for said in NOT_RELAY:
            self.assertIsNone(relayctl.parse(said), said)

    def test_minutes(self):
        for said, want in (("for an hour", 60), ("for half an hour", 30), ("for 45 minutes", 45),
                           ("for forty five minutes", 45), ("for 3 hours", 180),
                           ("for a minute", 1), ("for 2 and a half hours", 150),
                           ("until I resume it", None), ("", None),
                           ("for 99999 hours", relayctl.MAX_MINUTES)):
            self.assertEqual(relayctl.minutes_in(said), want, said)

    def test_mentions(self):
        self.assertTrue(relayctl.mentions("Shut down Relay"))
        self.assertTrue(relayctl.mentions("pause the model suggestions"))
        self.assertFalse(relayctl.mentions("shut down"))
        self.assertFalse(relayctl.mentions("relayed the news"))


class FixedRuleTest(unittest.TestCase):
    """commands.match: always on, also in model mode (the owner's mode)."""

    def test_both_modes(self):
        for said, want in PHRASES:
            if want is None:
                continue
            for mode in ("model", "rules"):
                self.assertEqual(commands.match(said, mode), want, (said, mode))

    def test_shut_down_relay_is_not_jarvis_shutdown(self):
        for said in ("shut down Relay", "turn off the Relay chip", "Shut down relay now",
                     "turn off Relay"):
            got = commands.match(said, "model")
            self.assertEqual(got[0], TOOL, said)
            self.assertNotEqual(got[0], "jarvis_shutdown")

    def test_shut_down_jarvis_still_is(self):
        for said in ("shut down Jarvis", "shut down", "Shut down.", "hey jarvis shut down",
                     "turn yourself off", "bye jarvis", "stop listening"):
            self.assertEqual(commands.match(said, "model"), ("jarvis_shutdown", {}), said)
            self.assertEqual(commands.match(said, "rules"), ("jarvis_shutdown", {}), said)

    def test_the_computer_is_still_refused(self):
        self.assertEqual(commands.match("shut down the computer", "model")[0], "answer")

    def test_plain_pause_is_not_relay(self):
        self.assertIsNone(commands.match("pause", "model"))
        self.assertEqual(commands.match("pause", "rules"), ("media", {"action": "pause"}))

    def test_one_more_safety_rule(self):
        self.assertEqual(commands.SAFETY_RULES, 11)
        self.assertEqual(len(commands._COMPILED[:commands.SAFETY_RULES]), 11)

    def test_second_hearing_never_shuts_jarvis(self):
        # app.py: when the first hearing is garbled, the second hearing's bare "shut down"
        # must not win over Relay's words in the first.
        src = (Path(__file__).resolve().parent.parent / "jarvis" / "app.py").read_text(
            encoding="utf-8")
        self.assertIn("relayctl.mentions(text)", src)


# ---- the LLM path -----------------------------------------------------------------------

class LlmPathTest(unittest.TestCase):
    """brain.sanity_check, whatever the model picked."""

    def check(self, said, tool, args=None, **kw):
        with mock.patch.object(brain, "gaming", lambda: None, create=True):
            return brain.sanity_check(said, tool, dict(args or {}), **kw)

    def test_shut_down_relay_never_shuts_jarvis(self):
        for said in ("shut down Relay", "turn off the Relay chip", "Hey Jarvis, shut down Relay"):
            self.assertEqual(self.check(said, "jarvis_shutdown")[0], TOOL, said)

    def test_shut_down_jarvis_still_works(self):
        for said in ("shut down Jarvis", "shut down", "Jarvis, shut down"):
            self.assertEqual(self.check(said, "jarvis_shutdown")[0], "jarvis_shutdown", said)

    def test_the_models_wrong_picks_are_fixed(self):
        self.assertEqual(self.check("pause Relay", "media", {"action": "pause"}), rc("pause"))
        self.assertEqual(self.check("start Relay", "open_app", {"name": "Relay"}), rc("start"))
        self.assertEqual(self.check("is Relay on", "answer", {"text": "Yes."}), rc("status"))
        self.assertEqual(self.check("pause the model suggestions for an hour", "screen_task",
                                    {"goal": "pause them", "app": "claude"}),
                         rc("pause", minutes=60))
        self.assertEqual(self.check("resume Relay", "ignore"), rc("resume"))

    def test_its_own_choice_is_decided_by_the_words(self):
        self.assertEqual(self.check("pause relay for 20 minutes", TOOL,
                                    {"action": "stop"}), rc("pause", minutes=20))
        self.assertEqual(self.check("shut down Relay", TOOL, {"action": "pause"}), rc("stop"))

    def test_relay_the_model_never_asked_for_is_ignored(self):
        self.assertEqual(self.check("what's the weather", TOOL, {"action": "stop"}),
                         ("ignore", {}))
        self.assertEqual(self.check("he said to turn it off", TOOL, {"action": "stop"}),
                         ("ignore", {}))

    def test_an_answer_to_jarvis_own_question_is_kept(self):
        got = self.check("for an hour", TOOL, {"action": "pause", "minutes": 60},
                         answering=True)
        self.assertEqual(got[0], TOOL)

    def test_relay_named_but_unclear_never_shuts_jarvis(self):
        got = self.check("shut down relay completely and forever", "jarvis_shutdown")
        self.assertNotEqual(got[0], "jarvis_shutdown")

    def test_talk_to_someone_else_is_ignored(self):
        self.assertEqual(self.check("guys, he said to pause Relay for a bit", TOOL, {"action": "pause"}),
                         ("ignore", {}))

    def test_shut_down_relay_said_to_others_never_shuts_jarvis(self):
        self.assertEqual(self.check("man, shut down relay", "jarvis_shutdown"), ("ignore", {}))

    def test_other_requests_are_untouched(self):
        self.assertEqual(self.check("pause the video", "media", {"action": "pause"}),
                         ("media", {"action": "pause"}))

    def test_spec_and_evidence_and_validate(self):
        spec = SPEC_BY_NAME[TOOL]
        self.assertFalse(spec.get("internal"))
        self.assertEqual(spec["required"], ["action"])
        self.assertEqual(spec["parameters"]["action"]["enum"], list(relayctl.ACTIONS))
        self.assertIn(TOOL, brain.EVIDENCE)
        self.assertEqual(validate(TOOL, {"action": "pause", "minutes": 60}),
                         {"action": "pause", "minutes": 60})
        with self.assertRaises(ToolError):
            validate(TOOL, {"action": "format_disk"})
        with self.assertRaises(ToolError):
            validate(TOOL, {})
        self.assertIn("relay_control", brain.system_prompt({}))
        self.assertIn("relay_control", brain._tool_list())
        self.assertTrue(brain.has_evidence("pause Relay", TOOL, {"action": "pause"}))


class FakeClient:
    def __init__(self, blocks):
        self.blocks = blocks
        self.messages = self

    def create(self, **req):
        usage = SimpleNamespace(input_tokens=300, output_tokens=30,
                                cache_read_input_tokens=3000, cache_creation_input_tokens=0)
        return SimpleNamespace(content=self.blocks, usage=usage, stop_reason="tool_use")


class ClaudeBrainDecideTest(unittest.TestCase):
    """Brain.decide end to end with a fake Claude client (no network, no credit)."""

    def setUp(self):
        self._saved = sys.modules.get("anthropic")
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("FakeBadRequest", (Exception,), {})
        sys.modules["anthropic"] = mod
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}),
                  mock.patch.object(credit, "FILE", Path(tmp.name) / "credit.json")):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("anthropic", None)
        else:
            sys.modules["anthropic"] = self._saved

    def decide(self, said, tool, args):
        c = FakeClient([SimpleNamespace(type="tool_use", name=tool, input=args)])
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5"}, client=c)
        return b.decide(said, None)

    def test_claude_picks_relay_control(self):
        self.assertEqual(self.decide("pause relay for an hour", TOOL,
                                     {"action": "pause", "minutes": 60}),
                         rc("pause", minutes=60))

    def test_claude_picks_shutdown_for_shut_down_relay(self):
        self.assertEqual(self.decide("shut down Relay", "jarvis_shutdown", {}), rc("stop"))

    def test_claude_still_shuts_jarvis_down(self):
        self.assertEqual(self.decide("shut down Jarvis", "jarvis_shutdown", {}),
                         ("jarvis_shutdown", {}))

    def test_relay_is_a_public_claude_tool(self):
        names = {t["name"] for t in cloud_brain.claude_tools()}
        self.assertIn(TOOL, names)


# ---- the work: a fake Relay server, a fake process table --------------------------------

class FakeRelayServer:
    """Relay's pause endpoints on a random local port, in memory only."""

    def __init__(self):
        outer = self
        self.state = {"paused": False, "until": None}
        self.posts = []
        self.gets = 0

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, d):
                body = json.dumps(d).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.gets += 1
                if self.path == "/api/pause":
                    self._json(outer.state)
                else:
                    self.send_error(404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.posts.append((self.path, body, self.headers.get("Origin")))
                if self.path == "/api/pause":
                    m = body.get("minutes")
                    outer.state = {"paused": True,
                                   "until": (1_800_000_000 + m * 60) if m else None}
                    self._json(outer.state)
                elif self.path == "/api/resume":
                    outer.state = {"paused": False, "until": None}
                    self._json(outer.state)
                else:
                    self.send_error(404)

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeWorld(relayctl.World):
    """The real HTTP (to the fake server), a fake process table, kills and launches."""

    def __init__(self, procs=(), server_comes_up_after_start=None):
        self.procs = list(procs)
        self.killed = []
        self.server_starts = 0
        self.helper_starts = 0
        self.slept = 0.0
        self.shortcut_exists = True
        self.server_comes_up = server_comes_up_after_start      # a FakeRelayServer or None
        self.list_fails = False

    def helper_processes(self):
        if self.list_fails:
            raise OSError("no process table")
        return list(self.procs)

    def kill(self, pid):
        self.killed.append(pid)
        self.procs = [p for p in self.procs if p != pid]

    def start_server(self):
        self.server_starts += 1
        if not self.shortcut_exists:
            return False
        if self.server_comes_up is not None:
            relayctl.BASE_URL = "http://127.0.0.1:%d" % self.server_comes_up.port
        return True

    def start_helper(self):
        self.helper_starts += 1
        self.procs.append(9999)
        return True

    def sleep(self, seconds):
        self.slept += seconds


class ControlBase(unittest.TestCase):
    def setUp(self):
        self.server = FakeRelayServer()
        self.addCleanup(self.server.close)
        self._url = relayctl.BASE_URL
        relayctl.BASE_URL = "http://127.0.0.1:%d" % self.server.port
        self.addCleanup(setattr, relayctl, "BASE_URL", self._url)
        # No test may ever list, kill or start a real process, or open a real shortcut.
        for target in ("subprocess", "os"):
            pass
        for p in (mock.patch.object(relayctl.subprocess, "run", side_effect=AssertionError(
                      "a real process call")),
                  mock.patch.object(relayctl.subprocess, "Popen", side_effect=AssertionError(
                      "a real process start")),
                  mock.patch.object(relayctl.os, "startfile", side_effect=AssertionError(
                      "a real shortcut start"), create=True)):
            p.start()
            self.addCleanup(p.stop)


class PauseResumeTest(ControlBase):
    def test_pause_until_resumed(self):
        w = FakeWorld()
        self.assertEqual(relayctl.control("pause", None, w), "Relay is paused until you resume it.")
        self.assertEqual(self.server.posts, [("/api/pause", {}, None)])
        self.assertTrue(self.server.state["paused"])

    def test_pause_for_an_hour(self):
        out = relayctl.control("pause", 60, FakeWorld())
        self.assertEqual(out, "Relay paused for 1 hour.")
        self.assertEqual(self.server.posts, [("/api/pause", {"minutes": 60}, None)])

    def test_pause_lengths_read_plainly(self):
        self.assertEqual(relayctl.control("pause", 20, FakeWorld()), "Relay paused for 20 minutes.")
        self.assertEqual(relayctl.control("pause", 90, FakeWorld()), "Relay paused for 90 minutes.")
        self.assertEqual(relayctl.control("pause", 120, FakeWorld()), "Relay paused for 2 hours.")

    def test_resume(self):
        self.server.state = {"paused": True, "until": None}
        self.assertEqual(relayctl.control("resume", None, FakeWorld()), "Relay is back on.")
        self.assertEqual(self.server.posts, [("/api/resume", {}, None)])
        self.assertFalse(self.server.state["paused"])

    def test_status_on_paused_off(self):
        w = FakeWorld(procs=[111])
        self.assertEqual(relayctl.control("status", None, w), "Relay is on. Desk helper on.")
        self.server.state = {"paused": True, "until": None}
        self.assertEqual(relayctl.control("status", None, FakeWorld()),
                         "Relay is paused until you resume it. Desk helper off.")
        self.server.state = {"paused": True, "until": 1_800_000_000}
        out = relayctl.control("status", None, FakeWorld())
        self.assertTrue(out.startswith("Relay is paused until "), out)
        self.assertEqual([p for p in self.server.posts], [])          # status never posts
        self.server.close()
        relayctl.BASE_URL = "http://127.0.0.1:%d" % free_port()
        self.assertEqual(relayctl.control("status", None, FakeWorld()), "Relay isn't running.")

    def test_status_when_the_process_list_fails(self):
        w = FakeWorld()
        w.list_fails = True
        self.assertEqual(relayctl.control("status", None, w), "Relay is on.")

    def test_server_down(self):
        self.server.close()
        relayctl.BASE_URL = "http://127.0.0.1:%d" % free_port()
        self.assertEqual(relayctl.control("pause", None, FakeWorld()), relayctl.CANT_REACH)
        self.assertEqual(relayctl.control("resume", None, FakeWorld()), relayctl.CANT_REACH)

    def test_the_server_is_only_asked_for_pause_state(self):
        w = FakeWorld(procs=[1])
        for a in ("pause", "resume", "stop", "start", "status"):
            relayctl.control(a, None, w)
        self.assertTrue(all(p[0] in ("/api/pause", "/api/resume") for p in self.server.posts))

    def test_a_bad_action(self):
        self.assertEqual(relayctl.control("explode", None, FakeWorld()),
                         "I can't do that with Relay.")


class StopStartTest(ControlBase):
    def test_stop_pauses_and_ends_only_the_desk_helper(self):
        w = FakeWorld(procs=[321, 654])
        out = relayctl.control("stop", None, w)
        self.assertEqual(out, "Relay is off. Say start Relay to bring it back.")
        self.assertEqual(self.server.posts, [("/api/pause", {}, None)])
        self.assertEqual(sorted(w.killed), [321, 654])
        self.assertEqual(w.server_starts, 0)

    def test_stop_with_no_helper_running(self):
        w = FakeWorld()
        self.assertEqual(relayctl.control("stop", None, w),
                         "Relay is off. Say start Relay to bring it back.")
        self.assertEqual(w.killed, [])
        self.assertTrue(self.server.state["paused"])

    def test_stop_when_the_server_is_down_still_closes_the_helper(self):
        self.server.close()
        relayctl.BASE_URL = "http://127.0.0.1:%d" % free_port()
        w = FakeWorld(procs=[5])
        out = relayctl.control("stop", None, w)
        self.assertEqual(w.killed, [5])
        self.assertIn("closed the desk helper", out)

    def test_stop_never_has_a_way_to_stop_the_server(self):
        # The world has no "stop the server": only pause endpoints and the helper's pids.
        self.assertFalse(hasattr(relayctl.World, "stop_server"))
        w = FakeWorld(procs=[1])
        relayctl.control("stop", None, w)
        self.assertEqual(self.server.state["paused"], True)             # server still answering
        self.assertEqual(relayctl.control("status", None, FakeWorld()),
                         "Relay is paused until you resume it. Desk helper off.")

    def test_start_when_everything_is_up_and_the_helper_is_off(self):
        self.server.state = {"paused": True, "until": None}
        w = FakeWorld()
        self.assertEqual(relayctl.control("start", None, w), "Relay is on.")
        self.assertFalse(self.server.state["paused"])
        self.assertEqual((w.server_starts, w.helper_starts), (0, 1))

    def test_start_leaves_a_running_helper_alone(self):
        w = FakeWorld(procs=[77])
        relayctl.control("start", None, w)
        self.assertEqual((w.server_starts, w.helper_starts), (0, 0))

    def test_start_brings_the_server_up_through_its_shortcut(self):
        # The "down" server: nothing listens on the first port; the shortcut brings up the
        # fake server (the world repoints the URL when it "starts" it).
        relayctl.BASE_URL = "http://127.0.0.1:%d" % free_port()
        w = FakeWorld(server_comes_up_after_start=self.server)
        out = relayctl.control("start", None, w)
        self.assertEqual(out, "Relay is on.")
        self.assertEqual(w.server_starts, 1)
        self.assertEqual(w.helper_starts, 1)
        self.assertEqual([p[0] for p in self.server.posts], ["/api/resume"])

    def test_start_when_the_server_never_answers(self):
        relayctl.BASE_URL = "http://127.0.0.1:%d" % free_port()
        w = FakeWorld()                                  # the shortcut "starts" nothing
        with mock.patch.object(relayctl, "SERVER_WAIT_S", 2.0):
            out = relayctl.control("start", None, w)
        self.assertEqual(out, "I started Relay's server, but it isn't answering yet.")
        self.assertGreaterEqual(w.slept, 2.0)
        self.assertEqual(w.helper_starts, 0)

    def test_start_without_the_shortcut(self):
        relayctl.BASE_URL = "http://127.0.0.1:%d" % free_port()
        w = FakeWorld()
        w.shortcut_exists = False
        self.assertEqual(relayctl.control("start", None, w),
                         "Relay's server isn't running and I couldn't start it.")


class ProcessTableTest(unittest.TestCase):
    def test_only_the_desk_helper_matches(self):
        rows = [
            {"ProcessId": 10, "CommandLine": 'powershell.exe -NoProfile -STA -File '
             '"C:\\Tools\\relay\\deskhelper\\DeskHelper.ps1" -NoAuto'},
            {"ProcessId": 11, "CommandLine": "powershell.exe -File E:\\other\\Thing.ps1"},
            {"ProcessId": 12, "CommandLine": None},
            {"ProcessId": 13, "CommandLine": "powershell.exe -File "
             "c:/tools/relay/deskhelper/deskhelper.ps1"},
            {"ProcessId": 14, "CommandLine": "powershell.exe -File "
             "C:\\Tools\\relay\\deskhelper\\DeskHelper.ps1"},
            {"ProcessId": "bad", "CommandLine": "relay\\deskhelper\\deskhelper.ps1"},
            {"CommandLine": "relay\\deskhelper\\deskhelper.ps1"},
        ]
        self.assertEqual(relayctl.pids_from_table(rows, own_pid=14), [10, 13])
        self.assertEqual(relayctl.pids_from_table(rows[0], own_pid=0), [10])   # one row = dict
        self.assertEqual(relayctl.pids_from_table([], 0), [])
        self.assertEqual(relayctl.pids_from_table(None, 0), [])

    def test_the_real_world_reads_cim_and_never_names_the_script(self):
        table = json.dumps([
            {"ProcessId": 21, "CommandLine": "powershell.exe -File "
             "\"C:\\Tools\\relay\\deskhelper\\DeskHelper.ps1\" -NoAuto"},
            {"ProcessId": 22, "CommandLine": "powershell.exe -File C:\\x\\y.ps1"}])
        with mock.patch.object(relayctl.subprocess, "run",
                               return_value=SimpleNamespace(stdout=table)) as run:
            pids = relayctl.World().helper_processes()
        self.assertEqual(pids, [21])
        cmd = run.call_args.args[0]
        self.assertNotIn("deskhelper", " ".join(cmd).lower())     # the query never matches itself
        self.assertIn("Win32_Process", " ".join(cmd))

    def test_the_real_world_kills_one_pid_politely_and_nothing_else(self):
        with mock.patch.object(relayctl.subprocess, "run") as run:
            relayctl.World().kill(321)
        self.assertEqual(run.call_args.args[0], ["taskkill", "/PID", "321", "/F"])

    def test_the_real_world_starts_the_helper_without_vbscript(self):
        with tempfile.TemporaryDirectory() as d:
            ps1 = Path(d) / "DeskHelper.ps1"
            ps1.write_text("x")
            with mock.patch.object(relayctl, "HELPER_PS1", str(ps1)), \
                    mock.patch.object(relayctl.subprocess, "Popen") as popen:
                self.assertTrue(relayctl.World().start_helper())
            cmd = popen.call_args.args[0]
            self.assertEqual(cmd[0], "powershell.exe")
            self.assertEqual(cmd[-2:], [str(ps1), "-NoAuto"])
            self.assertIn("-STA", cmd)
            self.assertNotIn("wscript", " ".join(cmd).lower())
            with mock.patch.object(relayctl, "HELPER_PS1", str(Path(d) / "missing.ps1")), \
                    mock.patch.object(relayctl.subprocess, "Popen") as popen:
                self.assertFalse(relayctl.World().start_helper())
            popen.assert_not_called()

    def test_the_real_world_opens_the_startup_shortcut(self):
        with tempfile.TemporaryDirectory() as d:
            startup = Path(d) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
            startup.mkdir(parents=True)
            with mock.patch.dict(os.environ, {"APPDATA": d}), \
                    mock.patch.object(relayctl.os, "startfile", create=True) as sf:
                self.assertFalse(relayctl.World().start_server())          # no shortcut yet
                sf.assert_not_called()
                (startup / "Relay Server.lnk").write_text("x")
                self.assertTrue(relayctl.World().start_server())
            sf.assert_called_once_with(str(startup / "Relay Server.lnk"))

    def test_the_real_constants(self):
        self.assertEqual(relayctl.BASE_URL, "http://127.0.0.1:8765")
        self.assertTrue(relayctl.HELPER_PS1.endswith("DeskHelper.ps1"))
        self.assertEqual(relayctl.SERVER_SHORTCUT, "Relay Server.lnk")


class ToolPlanTest(ControlBase):
    """tools.plan('relay_control', ...) with the fake world."""

    def setUp(self):
        super().setUp()
        self.world = FakeWorld(procs=[42])
        p = mock.patch.object(relayctl, "World", lambda: self.world)
        p.start()
        self.addCleanup(p.stop)

    def tools(self):
        t = Tools.__new__(Tools)
        t.cfg = {"general": {}}
        return t

    def test_pause_plan(self):
        p = self.tools().plan(TOOL, {"action": "pause", "minutes": 30})
        self.assertIsInstance(p, Plan)
        self.assertEqual(p.label, "Relay  \u00b7  pausing")
        self.assertEqual(p.run(), "Relay paused for 30 minutes.")
        self.assertFalse(p.shutdown)                    # never turns Jarvis off

    def test_stop_plan_does_not_shut_jarvis_down(self):
        p = self.tools().plan(TOOL, {"action": "stop"})
        self.assertFalse(p.shutdown)
        self.assertEqual(p.run(), "Relay is off. Say start Relay to bring it back.")
        self.assertEqual(self.world.killed, [42])

    def test_the_other_plans(self):
        t = self.tools()
        self.assertEqual(t.plan(TOOL, {"action": "resume"}).run(), "Relay is back on.")
        self.assertEqual(t.plan(TOOL, {"action": "start"}).run(), "Relay is on.")
        self.assertTrue(t.plan(TOOL, {"action": "status"}).run().startswith("Relay is on."))

    def test_bad_arguments_never_reach_the_work(self):
        with self.assertRaises(ToolError):
            self.tools().plan(TOOL, {"action": "kill_server"})
        self.assertEqual(self.world.killed, [])

    def test_a_pause_with_no_minutes_is_until_resumed(self):
        self.tools().plan(TOOL, {"action": "pause", "minutes": 0}).run()
        self.assertEqual(self.server.posts[-1][1], {})


# ---- the backup brain's port ------------------------------------------------------------

class PortMoveTest(unittest.TestCase):
    def test_the_backup_brain_is_not_on_relays_port(self):
        self.assertEqual(config.DEFAULTS["llm"]["port"] if hasattr(config, "DEFAULTS")
                         else self._llm_default(), 8775)

    @staticmethod
    def _llm_default():
        for name in ("DEFAULTS", "DEFAULT_CONFIG", "DEFAULT"):
            d = getattr(config, name, None)
            if isinstance(d, dict) and "llm" in d:
                return d["llm"]["port"]
        raise AssertionError("no default config found")

    def test_the_live_config_does_not_override_it(self):
        cfg = config.load() if hasattr(config, "load") else {}
        port = (cfg.get("llm") or {}).get("port")
        self.assertIn(port, (None, 8775))
        self.assertNotEqual(port, 8765)

    def test_reserved_lists_cover_the_new_port_and_relays(self):
        for ports in (phrase_learn.SKIP_PORTS, whisper_tune.RESERVED_PORTS):
            for p in (8765, 8766, 8767, 8775):
                self.assertIn(p, ports)
        self.assertNotIn(8775, whisper_tune.EVAL_PORTS)
        self.assertIsNone(whisper_tune.pick_port(lambda p: True,
                                                 candidates=(8765, 8775, 8766, 8767)))

    def test_phrase_learn_never_hands_out_a_reserved_port(self):
        with mock.patch.object(phrase_learn.socket, "socket") as sock:
            ctx = sock.return_value.__enter__.return_value
            ctx.getsockname.side_effect = [("127.0.0.1", 8775), ("127.0.0.1", 8765),
                                           ("127.0.0.1", 9100)]
            self.assertEqual(phrase_learn.free_port(), 9100)

    def test_the_idle_replay_has_its_own_spare_port(self):
        import inspect
        default = inspect.signature(idlereplay.OwnServerLoader.__init__).parameters["port"].default
        self.assertNotIn(default, (8765, 8775))

    def test_the_new_ports_can_be_bound(self):
        # 8775 must be free on this PC (8765 is the Relay server's). Skipped when something
        # else holds it right now, with the reason, so a real clash is visible.
        for port in (8775, 8777):
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", port))
                except OSError as e:
                    self.fail(f"port {port} is not free: {e}")


class CatalogTest(unittest.TestCase):
    def test_commands_are_listed(self):
        from jarvis import catalog
        entries = [e for e in catalog.BASE if e["action"] == TOOL]
        self.assertGreaterEqual(len(entries), 3)
        said = " ".join(" ".join(e["say"]) for e in entries).lower()
        for phrase in ("pause relay", "resume relay", "shut down relay", "start relay",
                       "is relay on", "turn off the relay chip",
                       "pause the model suggestions for an hour"):
            self.assertIn(phrase, said)
        for e in entries:
            self.assertIn(e["bucket"], catalog.BUCKET_IDS)
        # every example phrase in the help page really does what it says
        for e in entries:
            for s in e["say"]:
                got = commands.match(s, "model")
                self.assertIsNotNone(got, s)
                self.assertEqual(got[0], TOOL, s)

    def test_no_dashes_in_the_new_text(self):
        src = (Path(__file__).resolve().parent.parent / "jarvis" / "relayctl.py").read_text(
            encoding="utf-8")
        self.assertNotIn("\u2014", src)
        self.assertNotIn("\u2013", src)


if __name__ == "__main__":
    unittest.main()
