"""Safety checks that had a hole (strict review, 2026-12-25): the window list on a busy PC, a stream nobody waits
for, the cost of half an answer, ordinary words hidden as passwords, a Windows tool in quotes.
Fakes and a small server on this PC only: no internet, no real windows, nothing is run."""
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic

from jarvis import agent, cloud_brain, credit, livestate, spend, timing, titlemask
from jarvis.control_hands import command_does
from test_livestate import Base as Windows


class SlowNames(Windows):
    """The browser windows' names come late: the list still comes, and they count as not known."""

    def setUp(self):
        super().setUp()
        self.go = threading.Event()
        self.addCleanup(self.go.set)
        read = self.ls.name_of
        self.ls.name_of = lambda hwnd: (self.go.wait(5), read(hwnd))[1]
        for name in ("_NAMES", "_READER"):       # threads of their own: a slow one holds up no other test
            if hasattr(livestate, name):
                p = mock.patch.object(livestate, name, type(getattr(livestate, name))())
                p.start()
                self.addCleanup(p.stop)

    def test_the_window_list_comes_through_and_the_titles_stay_back(self):
        self.ls.names[200] = "Clinic - Brave (Private)"
        t = time.monotonic()
        s = livestate.snapshot(self.ls)          # the real budget
        self.assertLess(time.monotonic() - t, 0.4)
        self.assertIsNotNone(s)
        self.assertEqual({w.hwnd: w.title for w in s.windows},
                         {100: titlemask.GONE, 200: titlemask.GONE, 300: "Spotify Premium",
                          400: "notes.txt - Notepad", 500: "Downloads"})
        self.assertEqual((s.tabs, s.old_rows), ([], []))          # nor are the tabs of a window not known yet
        self.assertNotIn("Gmail", s.text())
        self.go.set()
        until = time.monotonic() + 3
        while self.ls.__dict__["_asked"] and time.monotonic() < until:
            time.sleep(0.01)
        s = livestate.snapshot(self.ls, budget_s=1.0)             # the late names are there now
        self.assertEqual([w.hwnd for w in s.windows if w.app == "Brave"], [100])
        self.assertIn("Gmail", s.windows[0].title)
        self.assertEqual(sorted(self.ls.asked), [100, 200])       # each was read once

    def test_a_window_that_hangs_is_not_waited_for_every_time(self):
        livestate.build(self.ls)
        t = time.monotonic()
        s = livestate.build(self.ls, deadline=time.monotonic())
        self.assertLess(time.monotonic() - t, livestate.NAMES_S / 2)
        self.assertEqual(s.windows[0].title, titlemask.GONE)

    def test_the_windows_come_even_when_the_tabs_overrun_their_time(self):
        self.go.set()
        with mock.patch.object(livestate._READER, "run", lambda *a: time.sleep(0.5)):
            s = livestate.snapshot(self.ls)
        self.assertIsNotNone(s)
        self.assertEqual((len(s.windows), s.partial, s.tabs), (5, True, []))

    def test_warm_reads_the_names_ahead(self):
        self.go.set()
        self.ls.reader = lambda: "loaded"
        t = time.monotonic()
        livestate.warm()
        self.assertLess(time.monotonic() - t, 0.1)
        until = time.monotonic() + 3
        while len(self.ls.__dict__.get("_marks", ())) < 2 and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(self.ls.__dict__["_marks"], {(100, 7): False, (200, 7): False})


def sse(kind, **more):
    return f"event: {kind}\ndata: {json.dumps(dict(more, type=kind))}\n\n".encode()


START = sse("message_start", message={
    "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": [],
    "stop_reason": None, "stop_sequence": None,
    "usage": {"input_tokens": 1000, "output_tokens": 2, "cache_read_input_tokens": 500, "cache_creation_input_tokens": 0}})
BLOCK = sse("content_block_start", index=0, content_block={"type": "text", "text": ""}) + \
    sse("content_block_delta", index=0, delta={"type": "text_delta", "text": "hi"})
REST = sse("content_block_stop", index=0) + \
    sse("message_delta", delta={"stop_reason": "end_turn", "stop_sequence": None}, usage={"output_tokens": 30}) + \
    sse("message_stop")
PING = sse("ping")


class HalfAnswers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        p = mock.patch.object(credit, "FILE", d / "credit.json")
        p.start()
        self.addCleanup(p.stop)
        spend.enable({}, ledger=d / "spend.jsonl", state=d / "state.json", command_log=d / "c.jsonl")
        self.addCleanup(spend.disable)
        spend.end_command()      # a command an earlier test file began in this process
        timing.enable({}, d / "timing.jsonl")
        self.addCleanup(timing.disable)
        self.ledger = d / "spend.jsonl"
        self.gone = threading.Event()            # the server saw the line close

    def rows(self):
        return [(r["purpose"], r["command"], r["units"]["in"], r["units"]["cache_read"], r["units"]["out"])
                for r in spend.read_ledger(self.ledger)]

    def client(self, *parts, pings=False):
        """The real SDK on a real line to a server here, which sends the parts, then pings or hangs up."""
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)

        def serve():
            line, _ = srv.accept()
            with line:
                got = b""
                while b"\r\n\r\n" not in got:
                    got += line.recv(65536)
                head, _, body = got.partition(b"\r\n\r\n")
                size = int(next(h.split(b":")[1] for h in head.lower().split(b"\r\n") if h.startswith(b"content-length")))
                while len(body) < size:          # an unread question would reset the line at the close
                    body += line.recv(65536)
                line.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n")
                try:
                    for p in parts:
                        time.sleep(p) if isinstance(p, float) else line.sendall(p)
                    until = time.monotonic() + 8
                    while pings and time.monotonic() < until:
                        line.sendall(PING)
                        time.sleep(0.05)
                except OSError:
                    self.gone.set()
        threading.Thread(target=serve, daemon=True).start()
        c = anthropic.Anthropic(api_key="test", max_retries=0, base_url=f"http://127.0.0.1:{srv.getsockname()[1]}")
        self.addCleanup(c.close)
        return c

    REQ = dict(model="claude-haiku-5-5", max_tokens=50, messages=[{"role": "user", "content": "x"}], timeout=6.0)

    def ask(self, client, timeout=6.0, cancel=None):
        me = SimpleNamespace(timeout=timeout, _call_timeout=None, cancel=cancel, model="claude-haiku-5-5")
        return cloud_brain.ClaudeBrain._ask_on(me, client, dict(self.REQ))

    def ended(self, name="claude-call"):
        """The call's thread is over."""
        until = time.monotonic() + 4
        while time.monotonic() < until:
            if not any(t.name == name for t in threading.enumerate()):
                return True
            time.sleep(0.02)
        return False

    def test_a_stream_of_pings_ends_when_nobody_waits(self):
        stop = threading.Event()
        threading.Timer(0.4, stop.set).start()
        spend.set_command("c1")
        self.addCleanup(spend.end_command)
        with self.assertRaises(anthropic.APITimeoutError):
            self.ask(self.client(START, BLOCK, pings=True), cancel=stop)
        spend.set_command("c2")                  # the next command has begun
        self.assertTrue(self.gone.wait(4), "the line stayed open")
        self.assertTrue(self.ended(), "the thread stayed")
        self.assertEqual(self.rows(), [("brain", "c1", 1000, 500, 2)])       # what had come, once, on its own command

    def test_pings_alone_cost_nothing_and_end_too(self):
        with self.assertRaises(anthropic.APITimeoutError):
            self.ask(self.client(pings=True), timeout=-0.6)                  # the limit + 1 s: 0.4 s
        self.assertTrue(self.gone.wait(3))
        self.assertTrue(self.ended())
        self.assertEqual(self.rows(), [])

    def test_a_stream_that_opens_after_he_stopped_is_closed(self):
        stop = threading.Event()
        real = timing.ask

        def late(client, req, on):
            stop.set()
            time.sleep(0.2)
            return real(client, req, on)
        with mock.patch.object(timing, "ask", late), self.assertRaises(anthropic.APITimeoutError):
            self.ask(self.client(pings=True), cancel=stop)
        self.assertTrue(self.gone.wait(4))
        self.assertTrue(self.ended())

    def test_half_an_answer_is_charged_once(self):
        with self.assertRaises(anthropic.APIConnectionError):
            self.ask(self.client(START, BLOCK))                              # the line ends in the middle
        self.assertEqual(self.rows(), [("brain", None, 1000, 500, 2)])
        with self.assertRaises(anthropic.APITimeoutError):                   # and so when its own limit ends it
            timing.ask(self.client(START, 0.3, BLOCK, 0.3, REST), dict(self.REQ, timeout=0.2), lambda name: None)
        self.assertEqual(self.rows()[1:], [("half answer", None, 1000, 500, 2)])

    def test_a_stopped_or_late_screen_task_closes_its_stream(self):
        for stopped in (True, False):
            self.gone.clear()
            before = len(self.rows())
            me, call = self.task(self.client(START, BLOCK, pings=True))
            t = time.monotonic()
            if stopped:
                me._cancelled = lambda: time.monotonic() - t > 0.4
            else:
                me.s["call_timeout"] = 1.0       # its least; it gives up 2 s after
            with self.assertRaises(agent.Stop):
                call()
            self.assertLess(time.monotonic() - t, 1 if stopped else 4)
            self.assertTrue(self.gone.wait(4), "the line stayed open")
            self.assertTrue(self.ended("jarvis-agent-call"), "the thread stayed")
            self.assertEqual(self.rows()[before:], [("screen task", "c7", 1000, 500, 2)])
            self.assertEqual(me.usage["in"], 1000)

    def test_a_stopped_screen_task_whose_answer_still_ends_is_charged_whole(self):
        me, call = self.task(self.client(START, 0.6, BLOCK, REST))
        t = time.monotonic()
        me._cancelled = lambda: time.monotonic() - t > 0.2
        with self.assertRaises(agent.Stop):
            call()
        self.assertTrue(self.ended("jarvis-agent-call"))
        self.assertEqual((self.rows(), me.usage["out"]), ([("screen task", "c7", 1000, 500, 30)], 30))

    def task(self, client):
        """A screen task's own call and count, without its screen."""
        me = SimpleNamespace(s={"call_timeout": 5}, _deadline=time.monotonic() + 9, clock=time.monotonic, _times=None,
                             client=client, command="c7", _cancelled=lambda: False, _lock=threading.Lock(), cost=0.0,
                             usage={"in": 0, "cached": 0, "written": 0, "out": 0})
        me._charge = lambda usage, model: agent.ScreenTask._charge(me, usage, model)
        return me, lambda: agent.ScreenTask._call(me, {k: v for k, v in self.REQ.items() if k != "timeout"}, self.REQ["model"])

    def test_a_screen_task_counts_half_an_answer_in_its_own_total_once(self):
        me, call = self.task(self.client(START, BLOCK))
        with self.assertRaises(anthropic.APIConnectionError):
            call()
        self.assertEqual(me.usage, {"in": 1000, "cached": 500, "written": 0, "out": 2})
        self.assertEqual(self.rows(), [("screen task", "c7", 1000, 500, 2)])
        self.assertAlmostEqual(me.cost, spend.read_ledger(self.ledger)[0]["usd"], 7)
        me, call = self.task(self.client(START, BLOCK, REST))                # a whole one: once, as before
        call()
        self.assertEqual(me.usage["out"], 30)
        self.assertEqual(self.rows()[1:], [("screen task", "c7", 1000, 500, 30)])
        me, call = self.task(self.client())                                  # nothing came: nothing to pay
        with self.assertRaises(anthropic.APIConnectionError):
            call()
        self.assertEqual((me.cost, len(self.rows())), (0.0, 2))

    def test_a_whole_answer_is_left_to_the_caller(self):
        resp = self.ask(self.client(START, BLOCK, REST))
        self.assertEqual(resp.usage.output_tokens, 30)
        self.assertEqual(self.rows(), [])                                    # ClaudeBrain._count charges it

    def test_a_stopped_answer_that_still_ends_is_charged_whole_and_once(self):
        stop = threading.Event()
        threading.Timer(0.3, stop.set).start()
        with self.assertRaises(anthropic.APITimeoutError):
            self.ask(self.client(START, 0.6, BLOCK, REST), cancel=stop)
        self.assertTrue(self.ended())
        self.assertEqual(self.rows(), [("brain", None, 1000, 500, 30)])

    def test_a_late_whole_answer_is_charged_once(self):
        """Not streamed: it can't be ended, comes after "terminate" and is charged when it comes."""
        stop, let = threading.Event(), threading.Event()
        usage = SimpleNamespace(input_tokens=7, output_tokens=3)
        timing.disable()

        def create(**req):
            stop.set()
            let.wait(3)
            return SimpleNamespace(usage=usage)
        with self.assertRaises(anthropic.APITimeoutError):
            self.ask(SimpleNamespace(messages=SimpleNamespace(create=create)), cancel=stop)
        let.set()
        self.assertTrue(self.ended())
        self.assertEqual(self.rows(), [("brain", None, 7, 0, 3)])


class OrdinaryWords(unittest.TestCase):
    def test_a_document_number_and_a_version_are_no_password(self):
        for line in ("r@x.com, Invoice#2026-12", "login using Python3.13!", "Login ravi / Ticket#2026-0412",
                     "r@x.com, Order#12-3456-7.", "sign in with OAuth2.0!!", "user guide / Node.js22.1!"):
            self.assertEqual(titlemask.mask(line), line)

    def test_a_password_shape_stays_hidden(self):
        for word in ("Rosewood@99", "Rose#wood12", "Rosewood#2026-12", "Order#2026", "Ticket#48213", "Invoice#2026-Rose",
                     "Invoice#2026-12Aa", "InVoice#2026-12", "Invoice@2026-12", "Rosewood3.13!", "Python#3.13", "Python3.13!Rose",
                     "Python313!", "Python3.13#", "xPython3.13!", "Rose.Python3.13!"):
            for before in ("r@x.com, ", "login using ", "Login ravi / "):
                self.assertNotIn(word, titlemask.mask(before + word))


class ToolsInQuotes(unittest.TestCase):
    """Plain strings only, and only tools that change a setting: nothing here is ever run."""
    DIR = "C:\\Windows\\System32\\"
    AWAY = "C:\\Program Files (x86)\\Some Kit\\10\\"

    def test_the_quotes_hide_no_tool(self):
        for tool, rest in (("sc.exe", "stop x"), ("sc", "config x start= auto"), ("reg.exe", "add HKCU\\Software\\X /v a"),
                           ("net.exe", "stop x"), ("netsh.exe", "winsock reset"), ("schtasks.exe", "/delete /tn x"),
                           ("takeown.exe", "/f a.txt"), ("bcdedit.exe", "/set x y"), ("wevtutil.exe", "cl x")):
            for q in "\"'":
                for folder in ("", self.DIR, self.AWAY, "%windir%\\system32\\", "..\\my tools\\", "C:/Apps/Some Kit/"):
                    for lead in ("", "& ", 'start "" ', "cd x && ", "cmd /c "):
                        line = f"{lead}{q}{folder}{tool}{q} {rest}"
                        self.assertEqual(command_does(line), "system", line)

    def test_the_other_kinds_too(self):
        for tool, rest, does in (("net.exe", "user a b /add", "lets in"), ("shutdown.exe", "/s", "off"),
                                 ("winget.exe", "uninstall x", "uninstalls"), ("cipher.exe", "/w:x", "deletes")):
            self.assertEqual(command_does(f'"{self.DIR}{tool}" {rest}'), does, tool)

    def test_what_only_shows_something_still_goes(self):
        for line in (f'"{self.DIR}sc.exe" query', f'"{self.DIR}reg.exe" query HKCU\\Software', f'"{self.DIR}net.exe" view',
                     f'"{self.AWAY}tool.exe" stop x', 'echo "sc.exe" stop x', 'python "C:\\Apps\\my tools\\sc.py" stop',
                     'git commit -m "sc stop x"', '"C:\\Program Files\\Git\\bin\\git.exe" status', 'cd "C:\\Apps\\Some Kit\\net"',
                     'type "C:\\a b\\reg.txt"', 'cmd /c "type C:\\a\\sc.exe"'):
            self.assertEqual(command_does(line), "", line)

    def test_what_was_found_before_is_found_still(self):
        self.assertEqual(command_does('cmd /c "del C:\\x\\y"'), "deletes")
        self.assertEqual(command_does(f"{self.DIR}sc.exe stop x"), "system")

    def test_a_full_path_without_quotes(self):
        for tool, rest, does in (("sc.exe", "stop x", "system"), ("reg.exe", "add HKCU\\Software\\X /v a", "system"),
                                 ("reg", "delete HKCU\\Software\\X", "deletes"), ("net.exe", "user a b /add", "lets in"),
                                 ("icacls.exe", "a.txt /grant b", "lets in"), ("shutdown.exe", "/s", "off"), ("shutdown", "/s", "off"),
                                 ("winget.exe", "uninstall x", "uninstalls"), ("cipher.exe", "/w:x", "deletes")):
            for folder in (self.DIR, "C:/Windows/System32/", "%windir%\\system32\\", "$env:windir\\system32\\", "\\\\pc\\c$\\x\\"):
                for lead in ("", "start ", "cd x && ", "cmd /c ", f"{self.DIR}cmd.exe /c ", f'"{self.DIR}cmd.exe" /c ', "C:\\Users\\x>"):
                    line = f"{lead}{folder}{tool} {rest}"
                    self.assertEqual(command_does(line), does, line)
        self.assertEqual(command_does("System32\\shutdown.exe /s"), "off")
        self.assertEqual(command_does("/usr/bin/shred a.txt"), "deletes")

    def test_a_path_to_something_else_still_goes(self):
        for line in (f"{self.DIR}sc.exe query", f"{self.DIR}reg.exe query HKCU\\Software", f"{self.DIR}net.exe view",
                     f"{self.DIR}shutdown.exe /a", f"{self.DIR}ipconfig.exe /all", "C:\\x\\python.exe C:\\x\\format.py",
                     ".\\format.ps1 a", "./format a", "scripts/format a", "npm run format", "node_modules/.bin/format a", "/format",
                     f"dir {self.DIR}shutdown.exe", f"echo {self.DIR}shutdown.exe /s", f"cd {self.DIR}", "/usr/bin/git status",
                     f"{self.DIR}cmd.exe /c dir", "C:\\x\\shutdown.exe.txt", "https://x.example/format a"):
            self.assertEqual(command_does(line), "", line)


class NoClaude(unittest.TestCase):
    """No model at all, or Claude down: what the lanes here can do runs, the rest is named."""

    def world(self, brain):
        from test_split import World
        w = World()
        w.a.extras_on, w.a.road = True, None
        w.a.brain = brain
        for p in (mock.patch("jarvis.extras.match", lambda *a, **k: None), mock.patch("jarvis.extras.asks", lambda *a: None),
                  mock.patch("jarvis.fastlane._ON", False), mock.patch("jarvis.quicklane._ON", False)):
            p.start()
            self.addCleanup(p.stop)
        w.a._extras_on = lambda: True
        return w

    PAUSE = ("media", {"action": "pause"})
    NETFLIX = ("open_app", {"name": "netflix"})

    def brains(self):
        yield None
        yield mock.Mock(decide=mock.Mock(side_effect=RuntimeError("Claude isn't ready")), last_source="claude", last_backup=None)

    def test_a_part_the_lanes_here_know_runs(self):
        for brain in self.brains():
            w = self.world(brain)
            entry = w.say("pause the video and open netflix")
            self.assertEqual(w.ran, [self.PAUSE, self.NETFLIX])
            self.assertEqual(entry["outcome"], "done")

    def test_the_other_part_is_named(self):
        for brain in self.brains():
            w = self.world(brain)
            entry = w.say("open netflix and tell me who won the match")
            self.assertEqual(w.ran, [self.NETFLIX])
            self.assertIn("failed", entry["outcome"])
            said = w.a._flash.call_args[0][0]
            self.assertIn('"tell me who won the match"', said)
            self.assertIn("Claude isn't answering", said)

    def test_talk_without_his_wake_word_gets_no_help_from_the_lanes(self):
        w = self.world(None)
        w.say("pause the video and open netflix", meta={"no_wake": True})
        self.assertNotIn(self.PAUSE, w.ran)

    def test_one_request_without_any_model(self):
        for lane in (None, mock.Mock(cfg={"memorized": False})):
            w = self.world(None)
            w.a.lane = lane
            w.say("open netflix")                                # a local lane needs no model
            w.say("pause the video")
            self.assertEqual(w.ran, [self.NETFLIX, self.PAUSE])
            entry = w.say("who won the match")
            self.assertEqual((len(w.ran), entry["outcome"]), (2, "no model"))

    def test_typed_words(self):
        from jarvis import split
        from jarvis.tools import ToolError
        w = self.world(None)
        self.assertEqual(split.words(w.a, "pause the video and open netflix"), ("steps", {"steps": [
            {"tool": "media", "args": {"action": "pause"}}, {"tool": "open_app", "args": {"name": "netflix"}}]}))
        with self.assertRaisesRegex(ToolError, 'did nothing.*"tell me who won the match"'):
            split.words(w.a, "open netflix and tell me who won the match")


if __name__ == "__main__":
    unittest.main()
