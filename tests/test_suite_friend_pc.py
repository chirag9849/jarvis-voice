"""What goes wrong on a friend's own PC (second look, 21 Dec 2026): letters outside English in the user folder, a Python
newer than the apps' packages, a download cut half way, a network that inspects secure connections, an update while an
app runs, and the folder "Remove Nova" says it deletes. Fakes and a local test server only: nothing real is changed.

The PowerShell scripts cannot run here, so what they pass to Python is run in Python, and the rest is read as text.
"""
import io
import json
import re
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from suite import cli, friend, manage, updates
from suite import world as W
from suite.context import make_ctx
from suite.plan import apply_plan, build_plan

from tests.suite_fakes import FakeWorld, temp_root, write_part

SUITE = Path(__file__).resolve().parent.parent / "suite"
PS1 = (SUITE / "Install-Suite.ps1").read_text(encoding="ascii")
APP = (SUITE / "SuiteApp.ps1").read_text(encoding="ascii")
HINDI = "C:\\Python312\\\u0918\u0930\\python.exe"            # made-up folders: the word for "house",
FRENCH = "C:\\Python312\\\u00e9t\u00e9 2026\\python.exe"         # and "summer 2026"


def finder_code() -> str:
    """The Python line Find-Python runs, put together from the script's own text."""
    block = PS1[PS1.index("    $code = "):]
    block = block[:block.index("\n    foreach ($t in $tries)")]
    return "".join(re.findall(r'"((?:[^"])*)"', block))


def ask_finder(exe: str, version=(3, 12, 10), prefix="C:\\Python312", platform="win-amd64") -> str:
    """What the finder prints on a Windows PC: standard output is a pipe in the ANSI code page (cp1252)."""
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="cp1252")
    with mock.patch.object(sys, "executable", exe), mock.patch.object(sys, "base_prefix", prefix), \
            mock.patch.object(sys, "version_info", version), mock.patch.object(sys, "maxsize", 2**63 - 1), \
            mock.patch.object(sys, "stdout", out), mock.patch("sysconfig.get_platform", lambda: platform):
        exec(finder_code(), {})
        out.flush()
    return raw.getvalue().decode("cp437")          # PowerShell 5.1 reads a pipe in the console's code page


class FindPythonTests(unittest.TestCase):
    def test_a_python_in_a_folder_with_other_letters_is_found(self):
        for exe in (HINDI, FRENCH, "C:\\Python312\\python.exe"):
            self.assertEqual(json.loads(ask_finder(exe))["exe"], exe)

    def test_store_and_too_new_and_too_old_are_told_apart(self):
        store = "C:\\Users\\Ann\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe"
        self.assertEqual(json.loads(ask_finder(store)), {"exe": "", "why": "store"})
        self.assertEqual(json.loads(ask_finder(FRENCH, (3, 15, 0))), {"exe": "", "why": "new"})
        self.assertEqual(json.loads(ask_finder(FRENCH, (3, 11, 9))), {"exe": "", "why": "old"})
        for v in ((3, 12, 0), (3, 13, 2), (3, 14, 1)):
            self.assertEqual(json.loads(ask_finder(FRENCH, v))["exe"], FRENCH)

    def test_an_arm_python_is_not_taken(self):
        self.assertEqual(json.loads(ask_finder(FRENCH, platform="win-arm64")), {"exe": "", "why": "arm"})
        self.assertEqual(PS1.count("winget.exe install -e --id Python.Python.3.12 --architecture x64 "), 1)      # the console

    def test_the_script_and_the_plan_name_the_same_newest_python(self):
        from suite.plan import NEWEST_PYTHON
        self.assertIn(f"<= ({NEWEST_PYTHON[0]}, {NEWEST_PYTHON[1]})", finder_code())
        self.assertIn(f'@("py", "-{NEWEST_PYTHON[0]}.{NEWEST_PYTHON[1]}")', PS1)

    def test_the_script_reads_the_answer_as_json(self):
        self.assertIn("ConvertFrom-Json", PS1[PS1.index("function Find-Python"):PS1.index("function Get-Python")])


class PlanPythonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        write_part(self.root, "jarvis")
        self.world = FakeWorld()
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")

    def run_plan(self):
        plan = build_plan(self.ctx.parts, self.ctx.layout, "windows", ["jarvis"], user="x")
        return apply_plan(self.world, plan, self.ctx.layout, self.ctx.parts, say=lambda *_: None)

    def test_a_python_newer_than_the_packages_is_a_plain_message(self):
        self.world.pyver = (3, 15, 0)
        res = self.run_plan()
        self.assertIn("Python 3.15", res["jarvis"])
        self.assertIn("too new", res["jarvis"])
        self.assertEqual(self.world.ran, [])

    def test_an_app_already_set_up_keeps_working_when_windows_gets_a_newer_python(self):
        py = self.ctx.layout.venv_python("jarvis", "windows")
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        (self.ctx.layout.venv("jarvis") / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
        self.world.pyver = (3, 15, 0)
        self.assertEqual(self.run_plan()["jarvis"], "ok")

    def test_a_failed_download_says_why_in_plain_words_first(self):
        for out, words in (("SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED]'))", "phone hotspot"),
                           ("ReadTimeoutError(\"HTTPSConnectionPool(host='files.pythonhosted.org')\")", "internet"),
                           ("ERROR: Could not install packages due to an OSError: [Errno 28] No space left on device",
                            "disk is full")):
            self.world.run_hook = lambda argv, cwd, inp, out=out: W.Ran(1, out) if "pip" in argv else None
            got = self.run_plan()["jarvis"]
            self.assertIn(words, got.split("\n")[0], got)
            self.assertIn(out[:20], got)                      # the tool's own last lines stay below


class FakeWindows(W.RealWorld):
    def platform(self):
        return "windows"


class RemoveFolderTests(unittest.TestCase):
    def test_the_delete_command_reaches_cmd_the_way_it_was_meant(self):
        folder = "C:\\Users\\Ann Lee\\AppData\\Local\\Suite"
        with mock.patch.object(W.subprocess, "Popen") as popen:
            self.assertTrue(FakeWindows().delete_folder_later(folder))
        given = popen.call_args.args[0]
        line = given if isinstance(given, str) else subprocess.list2cmdline(given)
        # cmd does not know \" : the folder must arrive as "C:\...", never as \"C:\...\"
        self.assertNotIn('\\"', line)
        # cmd /s /c takes off the first and the last quote and runs what is between them
        self.assertRegex(line, r'^cmd(\.exe)? /d /s /c "')
        inner = line[line.index('"') + 1:line.rindex('"')]
        self.assertIn(f'rmdir /s /q "{folder}"', inner)


class HalfServer(BaseHTTPRequestHandler):
    """Says how long the answer is, then closes the connection half way."""
    chunked = False

    def do_GET(self):
        self.protocol_version = "HTTP/1.1"
        self.send_response(200)
        if self.chunked:
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"400\r\n" + b"x" * 100)
        else:
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"x" * 100)
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, *a):
        pass


class CutDownloadTests(unittest.TestCase):
    def serve(self, chunked):
        handler = type("H", (HalfServer,), {"chunked": chunked})
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/x"

    def test_an_answer_cut_half_way_is_a_network_error(self):
        with mock.patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            for chunked in (False, True):
                with self.subTest(chunked=chunked), self.assertRaises(W.NetworkError):
                    W.RealWorld().http("GET", self.serve(chunked))

    def test_a_file_cut_half_way_is_a_network_error(self):
        with temp_root() as tmp, mock.patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            for chunked in (False, True):
                with self.subTest(chunked=chunked), self.assertRaises(W.NetworkError):
                    W.RealWorld()._download(self.serve(chunked), Path(tmp) / "f", 1 << 20)


class InspectedNetworkTests(unittest.TestCase):
    def test_activation_and_update_name_the_network_not_the_internet(self):
        world = FakeWorld()

        def inspected(*_a):
            raise W.NetworkError("CERTIFICATE_VERIFY_FAILED", cert_failed=True)
        world.http_handler = inspected
        with temp_root() as tmp:
            from suite.layout import Layout
            access = friend.Access(Layout(tmp), world, {"n": "1", "e": 65537, "url": "https://x.example/"})
            with self.assertRaises(friend.ActivationError) as err:
                access.activate("ABCD-2345")
            self.assertIn("phone hotspot", str(err.exception))
            with self.assertRaises(updates.UpdateError) as err2:
                updates.fetch(access, {"invite": "i", "pc": "p"}, "windows")
            self.assertIn("phone hotspot", str(err2.exception))


class UpdateWhileRunningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for pid in ("jarvis", "sb"):
            write_part(self.root, pid, stop={"kind": "event", "value": f"Local\\{pid}Stop"},
                       running={"kind": "mutex", "value": f"Local\\{pid}Run"})
        self.world = FakeWorld()
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.ctx.state.record_install("windows", ["jarvis", "sb"], "py", self.world.now())
        for pid in ("jarvis", "sb"):
            py = self.ctx.layout.venv_python(pid, "windows", windowless=True)
            py.parent.mkdir(parents=True)
            py.write_text("", encoding="utf-8")
        self.world.mutexes.add("Local\\jarvisRun")
        self.world.event_signal = lambda name: self.world.mutexes.discard("Local\\jarvisRun") or True
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\jarvisRun")
        self.said = []

    def test_a_running_app_is_closed_for_the_update_and_started_again(self):
        seen = []

        def installer(world, pack, target):
            seen.append(set(world.mutexes))
            return 0
        code = cli._install_over(self.ctx, self.said.append, installer)(self.world, self.root, self.root)
        self.assertEqual(code, 0)
        self.assertEqual(seen, [set()])                                  # nothing ran while files were replaced
        self.assertIn("Local\\jarvisRun", self.world.mutexes)            # the one that ran is back
        self.assertEqual(len(self.world.spawned), 1)                     # the one that did not is left alone

    def test_a_failed_installer_still_brings_the_app_back(self):
        code = cli._install_over(self.ctx, self.said.append, lambda *_: 5)(self.world, self.root, self.root)
        self.assertEqual(code, 5)
        self.assertIn("Local\\jarvisRun", self.world.mutexes)

    def test_the_update_command_uses_it(self):
        with mock.patch.object(self.ctx, "mode", "friend"), \
                mock.patch.object(updates, "run_friend_update", return_value=0) as run, \
                mock.patch.object(cli, "_install_over", return_value="wrapped"):
            args = cli._parser().parse_args(["update"])
            cli._update(args, self.ctx, self.world, self.said.append)
        self.assertEqual(run.call_args.kwargs["installer"], "wrapped")

    def test_installing_over_a_running_app_says_to_restart_it(self):
        events = []
        with mock.patch.object(manage, "apply_plan", return_value={"jarvis": "ok", "sb": "ok"}):
            manage.install(self.ctx, ["jarvis", "sb"], events.append)
        words = events[-1]["words"]
        self.assertIn("Jarvis", words)
        self.assertIn("Stop, then Start", words)


class ShortcutTests(unittest.TestCase):
    """WScript.Shell keeps a shortcut in the ANSI code page: a Hindi user name gave no Nova icon at all (the same fault
    as Relay's J214, fixed there in 3ea48d6)."""

    def made_with(self, path):
        with mock.patch.object(W.subprocess, "run") as run, mock.patch.object(W.os, "makedirs"):
            run.return_value = subprocess.CompletedProcess([], 0, "ok\n", "")
            self.assertTrue(FakeWindows().make_shortcut(path, "powershell.exe", "-File x", "C:\\x", "C:\\x\\a.ico", "d"))
        return run.call_args

    def test_a_path_with_other_letters_uses_the_unicode_interface(self):
        call = self.made_with(HINDI.replace("python.exe", "Nova.lnk"))
        script = call.args[0][-1]
        self.assertIn("Get-SuiteLink", script)
        self.assertTrue(Path(call.kwargs["env"]["SUITE_LINK_HELPER"]).is_file())
        self.assertIn("Bypass", call.args[0])

    def test_a_plain_path_is_made_as_before(self):
        self.assertNotIn("Get-SuiteLink", self.made_with("C:\\Users\\Ann\\Desktop\\Nova.lnk").args[0][-1])

    def test_the_helper_is_ascii_unicode_aware_and_in_the_pack(self):
        text = (SUITE / "ShellLink.ps1").read_bytes().decode("ascii")
        for piece in ("000214F9-0000-0000-C000-000000000046", "UnmanagedType.LPWStr", "function Get-SuiteLink"):
            self.assertIn(piece, text)
        builder = SUITE.parent / "suite-pack" / "build_pack.py"
        if builder.is_file():                                  # the pack builder is not in the public copy
            self.assertIn('"ShellLink.ps1"', builder.read_text(encoding="utf-8"))


class WindowWordsTests(unittest.TestCase):
    def test_a_double_click_that_stops_always_shows_a_message(self):
        stop = PS1[PS1.index("function Stop-Here"):PS1.index("function Find-Python")]
        self.assertIn("if ($Window)", stop)
        self.assertIn("Tell-Person", stop)
        # the box itself: the window's own, else the older one, else the plainest one Windows has
        log = (SUITE / "InstallLog.ps1").read_text(encoding="ascii")
        box = log[log.index("function Tell-Person"):log.index("function Free-MB")]
        for way in ("[System.Windows.MessageBox]::Show", "[System.Windows.Forms.MessageBox]::Show", "WScript.Shell"):
            self.assertIn(way, box)
        self.assertLess(box.index("Hide-Private $text"), box.index("MessageBox"))
        # and both hidden windows still say something when not even InstallLog.ps1 can be read
        for text in (PS1, APP):
            self.assertIn("WScript.Shell", text[text.index("\ntrap {"):text.index("exit 1", text.index("WScript.Shell"))])
        window = PS1[PS1.index("\nif ($Window) {"):PS1.index("# -Select a,b from cmd.exe")]
        self.assertRegex(window, r"(?s)try \{\s*& \(Join-Path \$PSScriptRoot \"SuiteApp\.ps1\"\).*?\} catch \{.*?Stop-Here")

    def test_a_no_to_windows_can_be_tried_again(self):
        done = APP[APP.index("$script:onInstalled = {"):APP.index("function Retry-Part")]
        self.assertIn("Show-Ending $e.code", done)
        self.assertIn('if ($number -eq 1223)', APP)
        self.assertIn('"Try again"', done)
        self.assertIn('$r.retry.Visibility = "Visible"', done)

    def test_the_install_record_is_read_as_utf8(self):
        for text in (PS1, APP):
            for line in text.splitlines():
                if "Get-Content" in line and ("install.json" in line or "$file" in line):
                    self.assertIn("-Encoding UTF8", line)


if __name__ == "__main__":
    unittest.main()
