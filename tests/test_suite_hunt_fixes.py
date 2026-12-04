"""Regression tests for the bugs the Suite hunt found (2026-12-02). Each test failed before its fix.

Fakes only: no network, no registry, no Task Scheduler, no real processes.
"""
import contextlib
import io
import json
import os
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from suite import addagent, cli, contract, friend, layout, status, updates
from suite.context import make_ctx
from suite.world import Ran

from tests.suite_fakes import FakeService, FakeWorld, friend_files, have_crypto, make_key, temp_root, write_part


def _quick_retries():
    """The file retries wait 0.05 s each; tests do not need to wait."""
    return mock.patch.object(friend, "TRY_WAIT_S", 0, create=True)


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class ActivationFileBase(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        self.key, self.public, _ = make_key()
        friend_files(self.root / "suite", self.public)
        write_part(self.root, "jarvis", running={"kind": "mutex", "value": "Local\\J"}, at_sign_in=True,
                   stop={"kind": "event", "value": "Local\\JStop"})
        self.world = FakeWorld()
        self.world.event_signal = self._stop_event
        self.service = FakeService(self.world, self.key)
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.access = self.ctx.access
        self.access.activate("abcd-2345")
        self.ctx.state.record_install("windows", ["jarvis"], "py", self.world.now())
        self.world.mutexes.add("Local\\J")
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\J")
        self.make_venv("jarvis")

    def make_venv(self, pid):
        for windowless in (False, True):
            exe = self.ctx.layout.venv_python(pid, "windows", windowless)
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_text("")
        (self.ctx.layout.venv(pid) / "pyvenv.cfg").write_text("home = C:\\Python312\n")

    def _stop_event(self, name):
        self.world.events.append(name)
        self.world.mutexes.discard("Local\\J")
        return True

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--root", str(self.root), *args], world=self.world, suite_dir=self.root / "suite")
        return code, out.getvalue()


class ShortFailedReadIsNotNotActivated(ActivationFileBase):
    """MAJOR 1: one PermissionError while reading activation.json stopped every part, and nothing restarted them."""

    def _flaky(self, fail_times):
        real = Path.read_text
        left = {"n": fail_times}

        def read_text(path, *a, **k):
            if path.name == friend.RECEIPT_NAME and left["n"] > 0:
                left["n"] -= 1
                raise PermissionError(13, "sharing violation")
            return real(path, *a, **k)
        return mock.patch.object(Path, "read_text", read_text)

    def test_one_held_read_is_tried_again(self):
        with _quick_retries(), self._flaky(1):
            self.assertEqual(self.access.status(), "ok")

    def test_check_with_a_held_file_stops_nothing(self):
        with _quick_retries(), self._flaky(1):
            code, out = self.cli("check")
        self.assertNotIn("not activated", out.lower())
        self.assertEqual(self.world.events, [])
        self.assertIn("Local\\J", self.world.mutexes)

    def test_a_file_held_for_long_reads_as_busy_and_stops_nothing(self):
        with _quick_retries(), self._flaky(10_000):
            self.assertEqual(self.access.status(), "busy")
            self.assertIsNotNone(self.access.block_message())        # nothing may start meanwhile
            code, out = self.cli("check")
        self.assertEqual(self.world.events, [])                       # nothing running is stopped for it
        self.assertIn("Local\\J", self.world.mutexes)
        self.assertNotIn("not activated", out.lower())
        self.assertIn("Nothing was switched off", out)

    def test_parts_the_check_stopped_start_again_once_access_reads_fine(self):
        # a read that fails in a way the retry does not cover (a damaged moment) stops the parts...
        with mock.patch.object(friend.Access, "_read", return_value=None):
            self.cli("check")
        self.assertNotIn("Local\\J", self.world.mutexes)
        self.assertEqual(self.ctx.state.read().get(cli.STOPPED_FLAG), ["jarvis"])
        # ...and the next check that reads access fine starts them again (before: "ok", so nothing did)
        code, out = self.cli("check")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.world.spawned), 1)
        self.assertIn("Local\\J", self.world.mutexes)
        self.assertEqual(self.ctx.state.read().get(cli.STOPPED_FLAG), [])
        self.cli("check")
        self.assertEqual(len(self.world.spawned), 1)                  # only once

    def test_a_stopped_part_that_does_not_start_at_sign_in_is_started_again_too(self):
        write_part(self.root, "helper", running={"kind": "mutex", "value": "Local\\H"},
                   stop={"kind": "event", "value": "Local\\HStop"})
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.ctx.state.record_install("windows", ["jarvis", "helper"], "py", self.world.now())
        self.world.mutexes.add("Local\\H")
        self.make_venv("helper")

        def stop(name):
            self.world.events.append(name)
            self.world.mutexes.discard("Local\\J" if name == "Local\\JStop" else "Local\\H")
            return True
        self.world.event_signal = stop
        self.world.on_spawn = lambda w, argv: w.mutexes.update({"Local\\J", "Local\\H"})
        with mock.patch.object(friend.Access, "_read", return_value=None):
            self.cli("check")
        self.assertEqual(self.ctx.state.read().get(cli.STOPPED_FLAG), ["helper", "jarvis"])
        self.cli("check")
        self.assertTrue({"Local\\J", "Local\\H"} <= self.world.mutexes)


class ActivationWriteIsRetried(ActivationFileBase):
    """MINOR 8: a bare os.replace lost a cancel answer when Windows held the file for a reader."""

    def test_a_cancel_is_recorded_when_the_first_replace_is_refused(self):
        real = os.replace
        left = {"n": 2}

        def replace(a, b):
            if left["n"] > 0:
                left["n"] -= 1
                raise PermissionError(13, "Access is denied")
            return real(a, b)
        self.service.state = "cancelled"
        with _quick_retries(), mock.patch("os.replace", replace):
            self.assertTrue(self.access.run_check())
        self.assertEqual(self.access.status(), "cancelled")

    def test_a_write_that_never_works_says_so_in_words(self):
        with _quick_retries(), mock.patch("os.replace", side_effect=PermissionError(13, None)):
            with self.assertRaises(friend.ActivationError) as cm:
                self.access.activate("abcd-2345")
        self.assertNotIn("None", str(cm.exception))


from tests.test_suite_pack import PACK_DIR, fake_jarvis, load  # noqa: E402


@unittest.skipUnless(PACK_DIR.is_dir() and have_crypto(), "suite-pack/ or cryptography is not here")
class BuildPackNamesAMissingPart(unittest.TestCase):
    """MAJOR 2: --second-brain DIR with no suite.json built a pack without Second Brain and exited 0."""

    def setUp(self):
        self.tmp = temp_root()
        self.base = Path(self.tmp.name)
        self.bp = load("build_pack")
        self.jarvis = fake_jarvis(self.base)
        self.sb = self.base / "sb"
        self.sb.mkdir()
        (self.sb / "README.md").write_text("hi", encoding="utf-8")
        self.agents = self.base / "agents-public"
        write_part(self.agents, "guardian")
        self.out = self.base / "out"
        self.out.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_second_brain_folder_with_no_part_stops_the_build(self):
        with self.assertRaises(self.bp.BuildError) as cm:
            self.bp.build(self.out, jarvis=self.jarvis, second_brain=self.sb, open_mode=True, zip_it=False,
                          log=lambda *_: None)
        self.assertIn("--second-brain", str(cm.exception))

    def test_an_agents_folder_with_no_part_stops_the_build(self):
        empty = self.base / "agents-empty"
        empty.mkdir()
        with self.assertRaises(self.bp.BuildError) as cm:
            self.bp.build(self.out, jarvis=self.jarvis, agents=empty, open_mode=True, zip_it=False,
                          log=lambda *_: None)
        self.assertIn("--agents", str(cm.exception))

    def test_main_exits_one_and_names_the_missing_part(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = self.bp.main(["--jarvis", str(self.jarvis), "--second-brain", str(self.sb),
                                 "--out", str(self.out), "--open", "--no-zip"])
        self.assertEqual(code, 1)
        self.assertIn("second-brain", out.getvalue())

    def test_batch_files_reach_the_pack_with_windows_line_ends(self):
        write_part(self.base, "sb", id="second-brain", title="Second Brain")
        (self.jarvis / "suite" / "Install-Suite.cmd").write_bytes(b"@echo off\nsetlocal\nif x==y (\n  echo a\n)\n")
        stage = self.bp.build(self.out, jarvis=self.jarvis, open_mode=True, zip_it=False, log=lambda *_: None)
        data = (stage / "suite" / "Install-Suite.cmd").read_bytes()
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))
        self.assertEqual(data.count(b"\r\n"), 5)
        self.assertNotIn(b"\r\r", data)

    def test_folders_with_parts_still_build(self):
        write_part(self.base, "sb", id="second-brain", title="Second Brain")
        (self.jarvis / "suite" / "Install-Suite.cmd").write_bytes(b"@echo off\nsetlocal\nif x==y (\n  echo a\n)\n")
        stage = self.bp.build(self.out, jarvis=self.jarvis, second_brain=self.sb, agents=self.agents,
                              open_mode=True, zip_it=False, log=lambda *_: None)
        self.assertTrue((stage / "second-brain" / "suite.json").is_file())


AGENT_TEMPLATE = {"id": "{{id}}", "title": "{{title}}", "about": "An agent called {{title}}.",
                  "start": ["pythonw", "agent.py"], "running": {"kind": "mutex", "value": "Local\\Agent-{{id}}"},
                  "stop": {"kind": "event", "value": "Local\\AgentStop-{{id}}"}, "platforms": ["windows"]}


class AddedAgentIsCoveredEverywhere(unittest.TestCase):
    """MAJOR 3: an added agent was not in install.json's selected parts: not in the window, not stopped by the kill
    switch, stop or remove."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis")
        t = self.root / "agents" / "_template"
        t.mkdir(parents=True)
        (t / "suite.json").write_text(json.dumps(AGENT_TEMPLATE), encoding="utf-8")
        (t / "agent.py").write_text("print('{{title}}')", encoding="utf-8")
        self.world = FakeWorld()

        def stop(name):
            self.world.events.append(name)
            self.world.mutexes.discard(name.replace("AgentStop-", "Agent-"))
            return True
        self.world.event_signal = stop

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--root", str(self.root), *args], world=self.world, stdin=io.StringIO(""),
                            suite_dir=self.root / "suite")
        return code, out.getvalue()

    def test_the_new_agent_shows_and_is_stopped_by_remove(self):
        self.cli("apply", "--select", "jarvis")
        code, out = self.cli("add-agent", "weather", "Weather Watcher")
        self.assertEqual(code, 0, out)
        self.assertNotIn("next time you open it", out)
        _, out = self.cli("status", "--json")
        data = json.loads(out)
        self.assertIn("weather", [p["id"] for p in data["parts"]])
        _, out = self.cli("checks", "--json")
        self.assertIn("venv:weather", [r["id"] for r in json.loads(out) if r["fix"]])   # Fix makes its venv
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.assertEqual([p.id for p in ctx.selected()], ["jarvis", "weather"])
        self.world.mutexes.add("Local\\Agent-weather")
        self.assertEqual(status.stop_all(ctx, lambda *_: None), ["weather"])     # what the kill switch runs
        self.world.mutexes.add("Local\\Agent-weather")
        self.cli("remove")
        self.assertIn("Local\\AgentStop-weather", self.world.events)
        self.assertNotIn("Local\\Agent-weather", self.world.mutexes)

    def test_adding_twice_never_lists_it_twice(self):
        self.cli("apply", "--select", "jarvis")
        self.cli("add-agent", "weather", "Weather Watcher")
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        addagent.select(ctx.state, "weather")
        self.assertEqual(ctx.state.read()["selected"], ["jarvis", "weather"])


class HalfMadeVenvIsMadeAgain(unittest.TestCase):
    """MINOR 5: a venv cut short (python.exe there, no pyvenv.cfg or no pip) was kept by apply and by Fix for good."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis")
        self.world = FakeWorld()
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.exe = self.ctx.layout.venv_python("jarvis", "windows")
        self.exe.parent.mkdir(parents=True)
        self.exe.write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--root", str(self.root), *args], world=self.world, stdin=io.StringIO(""),
                            suite_dir=self.root / "suite")
        return code, out.getvalue()

    def made(self):
        return [r["argv"] for r in self.world.ran if r["argv"][1:3] == ["-m", "venv"]]

    def test_apply_makes_a_venv_with_no_pyvenv_cfg_again(self):
        self.cli("apply", "--select", "jarvis")
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(self.made()[0][-1], "--clear")

    def test_fix_makes_it_again_and_the_check_says_not_yet_first(self):
        self.ctx.state.record_install("windows", ["jarvis"], "py", self.world.now())
        rows = {r["id"]: r for r in status.checks(self.ctx)}
        self.assertEqual(rows["venv:jarvis"]["status"], "NOT YET")
        self.cli("fix", "venv:jarvis")
        self.assertEqual(len(self.made()), 1)

    def test_a_venv_without_pip_is_made_again_and_its_packages_reinstalled(self):
        (self.ctx.layout.venv("jarvis") / "pyvenv.cfg").write_text("home = x\n")
        import hashlib
        same = hashlib.sha256((self.root / "jarvis" / "requirements.txt").read_bytes()).hexdigest()
        self.ctx.state.set_part("jarvis", venv=True, deps=same)          # its packages were recorded as installed
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "No module named pip") if argv[1:] == ["-c", "import pip"] \
            else None
        self.cli("apply", "--select", "jarvis")
        self.assertEqual([a[-1] for a in self.made()], ["--clear"])
        pip_installs = [r for r in self.world.ran if r["argv"][1:4] == ["-m", "pip", "install"]]
        self.assertEqual(len(pip_installs), 1, "its packages go in again, though the same list was recorded")

    def test_a_good_venv_is_kept(self):
        (self.ctx.layout.venv("jarvis") / "pyvenv.cfg").write_text("home = x\n")
        self.cli("apply", "--select", "jarvis")
        self.assertEqual(self.made(), [])


class AddAgentNamesAreSafe(unittest.TestCase):
    """MINOR 6 and 7: a title went into agent.py unescaped (code), and Windows device names passed as ids."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        t = self.root / "agents" / "_template"
        t.mkdir(parents=True)
        (t / "suite.json").write_text(json.dumps(AGENT_TEMPLATE), encoding="utf-8")
        (t / "agent.py").write_text('TITLE = "{{title}}"\nABOUT = "{{about}}"\n', encoding="utf-8")
        self.layout = layout.Layout(self.root, self.root / "suite")

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, agent_id, title, about=""):
        return addagent.add_agent(self.layout, agent_id, title, say=lambda *_: None, about=about)

    def test_a_title_that_would_become_code_is_refused(self):
        for title in ('x" ; import os #', 'Joe\'s "Daily" Brief', "a\\b", "{{id}}", "a`b", "a$b"):
            with self.assertRaises(addagent.AddAgentError, msg=title):
                self.add("weather", title)
        self.assertFalse((self.root / "agents" / "weather").exists())

    def test_a_description_with_a_new_line_or_a_quote_is_refused(self):
        for about in ("one\ntwo", 'say "hi"', "x" * 301):
            with self.assertRaises(addagent.AddAgentError, msg=about):
                self.add("weather", "Weather", about)

    def test_plain_punctuation_still_works(self):
        dest = self.add("weather", "Joe's Brief (daily), v2 & more", "Reads the weather. Twice a day!")
        self.assertIn("TITLE = \"Joe's Brief (daily), v2 & more\"", (dest / "agent.py").read_text(encoding="utf-8"))

    def test_windows_device_names_are_refused_as_ids(self):
        for name in ("con", "nul", "aux", "prn", "com1", "lpt9"):
            with self.assertRaises(addagent.AddAgentError, msg=name):
                self.add(name, "X")
            with self.assertRaises(contract.ContractError, msg=name):
                contract.validate(dict(AGENT_TEMPLATE, id=name, title="X", about="A.",
                                       running={"kind": "mutex", "value": "Local\\X"}, stop=None), self.root)


class ContractRefusesSystemSettings(unittest.TestCase):
    """MINOR 10: a part could ask the Suite to save proxy, TLS and Python-hook variables, show control characters,
    and name any Task Scheduler task."""

    BASE = {"id": "x", "title": "X", "about": "A.", "start": ["pythonw", "-m", "x"],
            "running": {"kind": "mutex", "value": "Local\\X"}, "platforms": ["windows"]}

    def check(self, **over):
        return contract.validate(dict(self.BASE, **over), Path("."))

    def key(self, env, why="Needed."):
        return self.check(keys=[{"env": env, "need": "optional", "why": why}])

    def test_proxy_tls_and_hook_names_are_refused(self):
        for env in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
                    "NODE_TLS_REJECT_UNAUTHORIZED", "PYTHONBREAKPOINT", "PYTHONWARNINGS", "PYTHONUTF8",
                    "PYTHONSAFEPATH", "LD_AUDIT", "PIP_INDEX_URL"):
            with self.assertRaises(contract.ContractError, msg=env):
                self.key(env)
        self.assertEqual(self.key("ANTHROPIC_API_KEY").keys[0]["env"], "ANTHROPIC_API_KEY")

    def test_why_and_note_must_be_plain_lines(self):
        with self.assertRaises(contract.ContractError):
            self.key("ANTHROPIC_API_KEY", why="read this\x1b[2J")
        with self.assertRaises(contract.ContractError):
            self.check(running={"kind": "mutex", "value": "Local\\X", "note": "a\nb"})
        self.assertTrue(self.check(running={"kind": "mutex", "value": "Local\\X", "note": "Its window."}))

    def test_task_name_must_be_one_of_the_suites(self):
        for bad in ("Suite check", "MicrosoftEdgeUpdateTaskMachineCore", "Jarvis at sign-in", "Sub-Agent 5 - X",
                    "Suite - "):
            with self.assertRaises(contract.ContractError, msg=bad):
                self.check(task_name=bad)
        for good in ("Suite - x", "Sub-Agent 05 - Rain", "Sub-Agent 00 - Orchestrator"):
            self.assertEqual(self.check(task_name=good).task_name, good)


class UnzipErrorsAreWords(unittest.TestCase):
    """MINOR 9: a damaged member or an unwritable file escaped unzip as a traceback; device names were allowed."""

    def setUp(self):
        self.tmp = temp_root()
        self.dest = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def zipped(self, files):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, text in files.items():
                z.writestr(name, text)
        return bytearray(buf.getvalue())

    def test_a_damaged_member_is_an_update_error(self):
        raw = self.zipped({"SuitePack/a.txt": "hello" * 1000})
        raw[40:60] = b"\xff" * 20                                     # damage the deflate stream
        with self.assertRaises(updates.UpdateError) as cm:
            updates.unzip(bytes(raw), self.dest, root="SuitePack")
        self.assertIn("damaged", str(cm.exception))

    def test_a_file_that_cannot_be_written_is_an_update_error(self):
        (self.dest / "SuitePack").write_text("a file where the folder should be")
        raw = self.zipped({"SuitePack/a.txt": "hi"})
        with self.assertRaises(updates.UpdateError) as cm:
            updates.unzip(bytes(raw), self.dest, root="SuitePack")
        self.assertIn("SuitePack/a.txt", str(cm.exception))

    def test_nothing_is_written_when_a_later_name_is_bad(self):
        raw = self.zipped({"SuitePack/a.txt": "hi", "SuitePack/../evil.txt": "x"})
        with self.assertRaises(updates.UpdateError):
            updates.unzip(bytes(raw), self.dest, root="SuitePack")
        self.assertFalse((self.dest / "SuitePack" / "a.txt").exists())

    def test_windows_device_names_are_not_allowed(self):
        for n in ("SuitePack/suite/NUL", "SuitePack/suite/con.txt", "SuitePack/suite/COM1", "SuitePack/aux/x.py",
                  "SuitePack/lpt9.log"):
            self.assertTrue(updates._bad_name(n, False), n)
        for n in ("SuitePack/suite/console.py", "SuitePack/auxiliary.txt", "SuitePack/com10.txt"):
            self.assertFalse(updates._bad_name(n, False), n)

    def test_the_persons_own_folders_are_kept_whatever_their_case(self):
        src, dest = self.dest / "src", self.dest / "dest"
        for top in ("Data", "jarvis"):
            (src / top).mkdir(parents=True)
            (src / top / "f.txt").write_text("new")
        (dest / "Data").mkdir(parents=True)
        (dest / "Data" / "f.txt").write_text("mine")
        updates._copy_over(src, dest)
        self.assertEqual((dest / "Data" / "f.txt").read_text(), "mine")
        self.assertEqual((dest / "jarvis" / "f.txt").read_text(), "new")


class WindowsScriptsByReading(unittest.TestCase):
    """MINOR 11 a and d: checks on the script text. Running them needs the Windows PC (see the report)."""

    SUITE = Path(__file__).resolve().parent.parent / "suite"

    def test_robocopy_never_retries_for_hours(self):
        text = (self.SUITE / "Install-Suite.ps1").read_text(encoding="utf-8")
        for line in [ln for ln in text.splitlines() if "robocopy.exe" in ln and not ln.strip().startswith("#")]:
            self.assertIn("/R:2", line)
            self.assertIn("/W:1", line)

    def test_the_cmd_says_plainly_when_it_runs_from_inside_the_zip(self):
        text = (self.SUITE / "Install-Suite.cmd").read_text(encoding="utf-8")
        self.assertIn('if not exist "%HERE%Install-Suite.ps1"', text)
        self.assertLess(text.index("if not exist"), text.index("powershell.exe"))

    def test_git_writes_batch_files_with_windows_line_ends(self):
        text = (self.SUITE / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.cmd text eol=crlf", text)


if __name__ == "__main__":
    unittest.main()
