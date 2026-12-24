"""The trial install and the stop fixes (release check 2026-12-04). Fakes only; nothing real is run.

A trial (apply --trial) must be safe on a PC that already runs the same apps: its own task names, tasks switched off,
no key saved, no app started, stopped or probed, and remove takes away exactly what it made.
"""
import json
import unittest
from pathlib import Path

from suite import status, tasks
from suite.context import make_ctx
from suite.world import HttpReply, Ran, RealWorld

from tests.suite_fakes import FakeWorld, friend_files, temp_root, write_part
from tests.test_suite_cli import run_cli

HIS_TASK = "Sub-Agent 01 - Outlook and Tasks Guardian"


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis", at_sign_in=True, setup=[["python", "scripts/setup_models.py", "--yes"]],
                   stop={"kind": "event", "value": "Local\\JarvisStop"},
                   running={"kind": "mutex", "value": "Local\\JarvisVoiceAssistant"},
                   keys=[{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "Claude."}])
        write_part(self.root, "guardian", at_sign_in=True, task_name=HIS_TASK,
                   stop={"kind": "port", "value": "8781"}, running={"kind": "port", "value": "8781"})
        w = self.world = FakeWorld()
        # what the owner's own PC already has
        w.tasks[HIS_TASK] = "<his task/>"
        w.env["ANTHROPIC_API_KEY"] = "his-own-value"
        w.mutexes.add("Local\\JarvisVoiceAssistant")
        w.ports.add(8781)
        self.probes = []
        real_port, real_mutex = w.port_open, w.mutex_exists
        w.port_open = lambda p: (self.probes.append(p), real_port(p))[1]
        w.mutex_exists = lambda n: (self.probes.append(n), real_mutex(n))[1]

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, stdin=""):
        return run_cli(list(args), self.world, self.root, stdin=stdin)

    def trial(self):
        code, out = self.cli("apply", "--trial", "--select", "jarvis", "guardian")
        self.assertEqual(code, 0, out)
        return out

    def test_trial_makes_only_its_own_tasks_switched_off(self):
        self.trial()
        w = self.world
        self.assertEqual(w.tasks[HIS_TASK], "<his task/>")                 # never overwritten
        made = sorted(n for n in w.tasks if n != HIS_TASK)
        self.assertEqual(made, ["Suite Trial - guardian", "Suite Trial - jarvis"])
        for name in made:
            self.assertIn("<Enabled>false</Enabled></Settings>".replace("</Settings>", ""), w.tasks[name])
            self.assertNotIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Enabled>true</Enabled>", w.tasks[name])
        self.assertEqual(w.env, {"ANTHROPIC_API_KEY": "his-own-value"})
        self.assertEqual(w.spawned, [])
        self.assertEqual(self.probes, [])                                  # his ports and mutexes never asked
        state = json.loads((self.root / "data" / "install.json").read_text(encoding="utf-8"))
        self.assertIs(state["trial"], True)

    def test_trial_status_start_stop_and_keys_change_nothing(self):
        self.trial()
        code, out = self.cli("status", "--json")
        data = json.loads(out)
        self.assertTrue(data["trial"])
        self.assertEqual({r["status"] for r in data["parts"]}, {"trial"})
        self.assertFalse(any(r["can_start"] or r["can_stop"] for r in data["parts"]))
        self.assertEqual(self.cli("start", "jarvis")[0], 1)
        self.assertEqual(self.cli("stop", "guardian")[0], 1)
        self.assertEqual(self.cli("set-key", "ANTHROPIC_API_KEY", stdin="new-value\n")[0], 1)
        self.assertEqual(self.cli("fix", "key:ANTHROPIC_API_KEY", stdin="new-value\n")[0], 1)
        w = self.world
        self.assertEqual(w.env, {"ANTHROPIC_API_KEY": "his-own-value"})
        self.assertEqual((w.spawned, w.events, w.requests, w.ended), ([], [], [], []))
        self.assertEqual(self.probes, [])

    def test_remove_takes_exactly_what_the_trial_made(self):
        self.trial()
        lnk = str(self.root / "Desktop" / "Suite Trial.lnk")
        self.assertEqual(self.cli("note-shortcut", lnk)[0], 0)
        self.assertEqual(self.cli("note-shortcut", "relative.lnk")[0], 1)
        self.assertEqual(self.cli("note-shortcut", str(self.root / "x.txt"))[0], 1)
        code, out = self.cli("remove")
        self.assertEqual(code, 0, out)
        w = self.world
        self.assertEqual(w.tasks, {HIS_TASK: "<his task/>"})
        self.assertEqual(w.deleted, [lnk])
        self.assertEqual(w.env, {"ANTHROPIC_API_KEY": "his-own-value"})
        self.assertEqual((w.spawned, w.events, w.requests, w.ended), ([], [], [], []))
        self.assertEqual(self.probes, [])

    def test_trial_is_sticky_and_never_turns_a_normal_install_into_one(self):
        self.trial()
        code, out = self.cli("apply", "--select", "jarvis")                 # an update runs apply without --trial
        self.assertEqual(code, 0, out)
        self.assertNotIn("Suite - jarvis", self.world.tasks)
        # a normal install elsewhere cannot be switched to a trial
        other = temp_root()
        try:
            root2 = Path(other.name)
            (root2 / "suite").mkdir()
            write_part(root2, "sb", at_sign_in=True)
            w2 = FakeWorld()
            self.assertEqual(run_cli(["apply", "--select", "sb"], w2, root2)[0], 0)
            code, out = run_cli(["apply", "--trial", "--select", "sb"], w2, root2)
            self.assertEqual(code, 1)
            self.assertIn("cannot become a trial", out)
        finally:
            other.cleanup()

    def test_skip_setup_leaves_the_setup_steps_out(self):
        code, out = self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")
        self.assertEqual(code, 0, out)
        self.assertFalse(any("setup_models" in " ".join(r["argv"]) for r in self.world.ran))

    def test_a_trial_check_task_has_its_own_name(self):
        self.assertEqual(tasks.check_task(True), "Suite Trial - check")
        self.assertEqual(tasks.check_task(False), "Suite check")
        self.assertEqual(tasks.task_name("guardian", HIS_TASK, trial=True), "Suite Trial - guardian")


class RehearsalTests(unittest.TestCase):
    """The one trial that may run the window's install: both marks in its record, in a SuiteTrial folder."""

    DESK, PROGS = "C:\\Users\\Ann\\Desktop", "C:\\Users\\Ann\\Start Menu\\Programs"

    def setUp(self):
        self.tmp = temp_root()
        self.world = FakeWorld()
        self.root = self.make("SuiteTrial")

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, name, record='{"trial": true, "rehearsal": true}'):
        root = Path(self.tmp.name) / name
        (root / "suite").mkdir(parents=True)
        (root / "data").mkdir()
        (root / "data" / "install.json").write_text(record, encoding="utf-8")
        write_part(root, "jarvis", at_sign_in=True, setup=[["python", "setup.py"]],
                   keys=[{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "Claude."}])
        return root

    def install(self, root):
        return run_cli(["install", "--progress-json", "--parts", "jarvis", "--options=", "--desktop", self.DESK,
                        "--programs", self.PROGS], self.world, root)

    def test_it_installs_with_a_trials_own_things_only(self):
        code, out = self.install(self.root)
        self.assertEqual(code, 0, out)
        w = self.world
        self.assertTrue(w.tasks and all(n.startswith("Suite Trial - ") for n in w.tasks), w.tasks)
        for xml in w.tasks.values():
            self.assertIn("<Enabled>false</Enabled>", xml)
        self.assertEqual(sorted(w.shortcuts), [self.DESK + "\\Nova Trial.lnk", self.PROGS + "\\Nova Trial.lnk"])
        self.assertEqual((w.uninstall, w.env, w.spawned, w.requests), ({}, {}, [], []))
        state = json.loads((self.root / "data" / "install.json").read_text(encoding="utf-8"))
        self.assertIs(state["trial"], True)

    def test_no_other_trial_can_install(self):
        for n, (name, record) in enumerate((("SuiteTrial", '{"trial": true}'), ("SuiteTrial", "broken"),
                                            ("SuiteTrial", '{"trial": true, "rehearsal": "yes"}'),
                                            ("Suite", '{"trial": true, "rehearsal": true}'))):
            code, out = self.install(self.make(f"{n}/{name}", record))
            self.assertEqual(code, 1, (name, record))
            self.assertIn('"ok": false', out.lower())
        self.assertEqual((self.world.tasks, self.world.shortcuts, self.world.ran), ({}, {}, []))

    def test_everything_else_a_trial_refuses_stays_refused(self):
        from suite.cli import TRIAL_REFUSES
        for args in (["activate"], ["update"], ["site"], ["add-agent"]):
            self.assertIn(args[0], TRIAL_REFUSES)
        self.assertEqual(run_cli(["set-key", "ANTHROPIC_API_KEY"], self.world, self.root, stdin="new\n")[0], 1)
        self.assertEqual(run_cli(["update"], self.world, self.root)[0], 1)
        self.assertEqual((self.world.env, self.world.requests), ({}, []))

    def test_the_keys_page_asks_for_no_pin_and_no_permission(self):
        for root, asks in ((self.root, False), (self.make("Suite", "{}"), True)):
            friend_files(root / "suite", {"n": "b" + "7" * 511, "e": 65537})
            out = run_cli(["needs", "--parts", "jarvis", "--json", "--into", str(root)], self.world, root)[1]
            data = json.loads(out)
            self.assertEqual((data["pin"]["needed"], bool(data["admin"])), (asks, asks), out)

    def test_a_missing_runtime_is_said_and_never_installed(self):
        self.world.vc_ok = False
        code, out = self.install(self.root)
        self.assertEqual(self.world.vc_installs, 0)


class NormalInstallGuardTests(unittest.TestCase):
    def test_a_normal_install_never_overwrites_a_task_it_did_not_make(self):
        tmp = temp_root()
        try:
            root = Path(tmp.name)
            (root / "suite").mkdir()
            write_part(root, "guardian", at_sign_in=True, task_name=HIS_TASK)
            w = FakeWorld()
            w.tasks[HIS_TASK] = "<his task/>"
            code, out = run_cli(["apply", "--select", "guardian"], w, root)
            self.assertEqual(code, 1)
            self.assertIn("Nova did not make it", out)
            self.assertEqual(w.tasks, {HIS_TASK: "<his task/>"})
            run_cli(["remove"], w, root)
            self.assertEqual(w.tasks, {HIS_TASK: "<his task/>"})            # and remove never deletes it
        finally:
            tmp.cleanup()


class StopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "agent", start=["pythonw", "server.py"], stop={"kind": "port", "value": "8799"},
                   running={"kind": "port", "value": "8799"})
        self.world = FakeWorld()
        self.assertEqual(run_cli(["apply", "--select", "agent"], self.world, self.root)[0], 0)
        self.world.ports.add(8799)      # it runs now (before the install, the guard would refuse: another copy)
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.part = self.ctx.part("agent")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_404_is_not_a_stop_and_the_own_venv_is_ended_instead(self):
        w = self.world
        w.http_handler = lambda *a: HttpReply(404, b"not found")
        self.ctx.layout.venv("agent").mkdir(parents=True, exist_ok=True)
        w.on_end = lambda world, folder: world.ports.discard(8799)
        ok, words = status.stop_part(self.ctx, self.part, wait_s=0)
        self.assertTrue(ok, words)
        self.assertEqual(w.ended, [str(self.ctx.layout.venv("agent"))])
        self.assertTrue(w.ended[0].startswith(str(self.root)))              # only this install's own folder

    def test_a_404_with_no_venv_is_reported_not_called_a_stop(self):
        self.world.http_handler = lambda *a: HttpReply(404, b"")
        ok, words = status.stop_part(self.ctx, self.part, wait_s=0)
        self.assertFalse(ok)
        self.assertIn("did not accept", words)
        self.assertEqual(self.world.ended, [])

    def test_a_200_is_a_stop(self):
        w = self.world

        def yes(*a):
            w.ports.discard(8799)
            return HttpReply(200, b"{}")
        w.http_handler = yes
        ok, _ = status.stop_part(self.ctx, self.part, wait_s=0)
        self.assertTrue(ok)
        self.assertEqual(w.ended, [])


class RealWorldVenvStopTests(unittest.TestCase):
    def test_only_programs_inside_the_venv_are_ended(self):
        world = RealWorld.__new__(RealWorld)
        world.user, world.sid = "", ""
        world.platform = lambda: "windows"
        calls = []
        listing = "\n".join([
            "100\t4\tD:\\Apps\\SuiteTrial\\venvs\\jarvis\\Scripts\\pythonw.exe",
            "101\t4\tD:\\Apps\\SuiteTrial\\venvs\\jarvis-old\\Scripts\\pythonw.exe",
            "102\t4\tD:\\Code\\Jarvis\\.venv\\Scripts\\pythonw.exe",
            "103\t4\t",
            "104\t4\td:\\apps\\suitetrial\\VENVS\\JARVIS\\Scripts\\python.exe",
            # the launcher's real Python (its child, outside the folder), and what that Python started
            "110\t100\tC:\\Python313\\pythonw.exe",
            "111\t110\tC:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe",
            "112\t100\tC:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe",
            "113\t110\tD:\\Apps\\SecondBrain\\.venv\\Scripts\\pythonw.exe",
        ])

        def run(argv, cwd=None, input=None, timeout=None):
            calls.append(argv)
            return Ran(0, listing) if argv[0] == "powershell" else Ran(0, "")
        world.run = run
        self.assertTrue(world.end_venv_processes("D:\\Apps\\SuiteTrial\\venvs\\jarvis"))
        killed = [a[2] for a in calls if a[0] == "taskkill"]
        # the launchers and the launcher's own Python child; never Brave, Spotify or Second Brain, never /T
        self.assertEqual(killed, ["110", "100", "104"])
        self.assertFalse(any("/T" in a for a in calls if a[0] == "taskkill"))
        self.assertIn("[Console]::OutputEncoding = [Text.Encoding]::UTF8", calls[0][-1])

    def test_not_on_windows_nothing_is_ended(self):
        world = RealWorld.__new__(RealWorld)
        world.platform = lambda: "linux"
        world.run = lambda *a, **k: self.fail("nothing may run")
        self.assertFalse(world.end_venv_processes("/x"))


class InstallerTextTests(unittest.TestCase):
    """Install-Suite.ps1 itself only runs on Windows; these read its text (release check 2026-12-04)."""

    def setUp(self):
        self.ps1 = (Path(__file__).resolve().parent.parent / "suite" / "Install-Suite.ps1").read_text(encoding="ascii")

    def test_the_main_body_is_inside_one_try(self):
        body = self.ps1[self.ps1.index("try {\nSay \"Nova installer\""):]
        self.assertIn("} catch {", body)
        self.assertIn("Stop-Here (\"The installer stopped: \"", body)

    def test_json_reads_never_redirect_stderr_under_stop(self):
        fn = self.ps1[self.ps1.index("function Suite-Json"):self.ps1.index("function Copy-Pack")]
        self.assertNotIn("2>&1", fn)
        self.assertIn('$ErrorActionPreference = "Continue"', fn)

    def test_python_312_first_and_64_bit_only(self):
        find = self.ps1[self.ps1.index("function Find-Python"):self.ps1.index("function Get-Python")]
        self.assertLess(find.index('@("py", "-3.12")'), find.index('@("py", "-3.13")'))
        self.assertIn("sys.maxsize > 2**32", find)

    def test_trial_switches_reach_the_suite_and_the_elevated_half(self):
        for word in ("[switch]$Trial", "[string[]]$Select", "[switch]$NoKeys", "[switch]$SkipSetup"):
            self.assertIn(word, self.ps1)
        self.assertIn('$applyArgs += "--trial"', self.ps1)
        self.assertIn('$applyArgs += "--skip-setup"', self.ps1)
        self.assertIn('$folderName = "SuiteTrial"', self.ps1)
        self.assertIn('$name = "Nova Trial.lnk"', self.ps1)
        start = self.ps1.index("if ($Elevate) {")
        elevate = self.ps1[start:self.ps1.index("Add-Type -AssemblyName", start)]
        for word in ('"-Trial"', '"-NoKeys"', '"-SkipSetup"', '"-Select"'):
            self.assertIn(word, elevate)
        body = self.ps1[self.ps1.index("# ---------------------------------------------------------------- the install"):]
        self.assertIn("if ($Trial -or $NoKeys)", body)

    def test_every_shortcut_is_recorded_before_it_is_made(self):
        fn = self.ps1[self.ps1.index("function Make-Shortcuts"):]
        self.assertLess(fn.index("Suite note-shortcut $lnk"), fn.index("Get-SuiteLink $lnk"))


if __name__ == "__main__":
    unittest.main()
