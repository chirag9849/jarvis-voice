"""The fixes after the independent check of the release branches (2026-12-04). Fakes only; nothing real is run.

M1: a normal install stops, before it changes anything, when a chosen app already runs or is installed on this PC some
other way; the trial has its own launcher. M2: a trial refuses Update, My agent website, Add an agent and Activate.
Then the twelve smaller points, each with its own test below.
"""
import base64
import hashlib
import json
import re
import unittest
from pathlib import Path

from suite import signing, status, updates
from suite.context import make_ctx
from suite.layout import ModeError
from suite.world import Ran, RealWorld

from tests.suite_fakes import (FakeService, FakeWorld, friend_files, have_crypto, make_key, sign, temp_root,
                               write_part)
from tests.test_suite_cli import run_cli

REPO = Path(__file__).resolve().parent.parent
SUITE = REPO / "suite"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis", at_sign_in=True,
                   stop={"kind": "event", "value": "Local\\JarvisStop"},
                   running={"kind": "mutex", "value": "Local\\JarvisVoiceAssistant"})
        write_part(self.root, "agent", at_sign_in=True, start=["pythonw", "server.py"],
                   stop={"kind": "port", "value": "8799"}, running={"kind": "port", "value": "8799"})
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, stdin=""):
        return run_cli(list(args), self.world, self.root, stdin=stdin)

    def nothing_changed(self):
        w = self.world
        self.assertEqual((w.ran, w.spawned, w.events, w.ended), ([], [], [], []))
        self.assertFalse((self.root / "data" / "install.json").exists())


class OtherInstallTests(Base):
    """M1: on a PC where the app already runs or has its own sign-in task, a normal install changes nothing."""

    def test_a_running_jarvis_stops_a_normal_install(self):
        self.world.mutexes.add("Local\\JarvisVoiceAssistant")
        code, out = self.cli("apply", "--select", "jarvis")
        self.assertEqual(code, 1)
        self.assertIn("already running on this PC from another install", out)
        self.assertIn("Remove that other copy first", out)       # a friend's pack has no trial launcher: not named
        self.assertNotIn("Install-Nova-Trial.cmd", out)
        (self.root / "suite").mkdir(exist_ok=True)
        (self.root / "suite" / "Install-Nova-Trial.cmd").write_text("rem", encoding="ascii")
        self.assertIn("Install-Nova-Trial.cmd", self.cli("apply", "--select", "jarvis")[1])
        self.assertEqual(self.world.tasks, {})
        self.nothing_changed()

    def test_an_answering_port_stops_a_normal_install(self):
        self.world.ports.add(8799)
        code, out = self.cli("apply", "--select", "agent")
        self.assertEqual(code, 1)
        self.assertIn("Agent is already running", out)
        self.nothing_changed()

    def test_his_own_jarvis_task_stops_a_normal_install(self):
        self.world.tasks["Jarvis at sign-in"] = "<his task/>"
        code, out = self.cli("apply", "--select", "jarvis")
        self.assertEqual(code, 1)
        self.assertIn("'Jarvis at sign-in' exists and Nova did not make it", out)
        self.assertEqual(self.world.tasks, {"Jarvis at sign-in": "<his task/>"})
        self.nothing_changed()

    def test_a_task_windows_cannot_answer_for_stops_it(self):
        self.world.task_unknown.add("Jarvis at sign-in")
        code, out = self.cli("apply", "--select", "jarvis")
        self.assertEqual(code, 1)
        self.assertIn("Windows could not say", out)
        self.nothing_changed()

    def test_a_trial_on_the_same_pc_goes_ahead_and_probes_nothing(self):
        w = self.world
        w.mutexes.add("Local\\JarvisVoiceAssistant")
        w.tasks["Jarvis at sign-in"] = "<his task/>"
        code, out = self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")
        self.assertEqual(code, 0, out)
        self.assertIn("Suite Trial - jarvis", w.tasks)
        self.assertEqual(w.tasks["Jarvis at sign-in"], "<his task/>")

    def test_its_own_install_can_run_again_while_its_app_runs(self):
        self.assertEqual(self.cli("apply", "--skip-setup", "--select", "jarvis")[0], 0)
        self.world.mutexes.add("Local\\JarvisVoiceAssistant")         # started by this install's own task
        code, out = self.cli("apply", "--skip-setup", "--select", "jarvis")
        self.assertEqual(code, 0, out)


class PreflightTests(Base):
    """The installer asks preflight against the unzipped pack (--root) before it copies into --into."""

    def setUp(self):
        super().setUp()
        self.into = self.root / "Install"

    def pre(self, *args):
        return self.cli("preflight", "--into", str(self.into), *args)

    def write_state(self, data):
        (self.into / "data").mkdir(parents=True, exist_ok=True)
        (self.into / "data" / "install.json").write_text(data if isinstance(data, str) else json.dumps(data))

    def test_an_empty_folder_on_a_clean_pc_may_go_ahead_and_nothing_is_written(self):
        self.assertEqual(self.pre("--select", "jarvis")[0], 0)
        self.assertEqual(self.pre("--trial", "--select", "jarvis")[0], 0)
        self.assertFalse(self.into.exists())
        self.nothing_changed()

    def test_a_normal_install_is_refused_where_another_copy_runs(self):
        self.world.mutexes.add("Local\\JarvisVoiceAssistant")
        code, out = self.pre("--select", "jarvis")
        self.assertEqual(code, 1)
        self.assertIn("changed nothing", out)
        self.assertFalse(self.into.exists())

    def test_a_trial_never_goes_over_a_normal_install(self):
        self.write_state({"selected": ["jarvis"]})
        code, out = self.pre("--trial", "--select", "jarvis")
        self.assertEqual(code, 1)
        self.assertIn("already has a normal install", out)

    def test_a_normal_install_never_goes_over_a_trial(self):
        self.write_state({"selected": ["jarvis"], "trial": True})
        code, out = self.pre("--select", "jarvis")
        self.assertEqual(code, 1)
        self.assertIn("holds a trial install", out)

    def test_an_unreadable_install_file_refuses_both(self):
        self.write_state("{not json")
        self.assertEqual(self.pre("--select", "jarvis")[0], 1)
        self.assertEqual(self.pre("--trial", "--select", "jarvis")[0], 1)

    def test_a_trial_folder_may_be_made_again(self):
        self.write_state({"selected": ["jarvis"], "trial": True})
        self.assertEqual(self.pre("--trial", "--select", "jarvis")[0], 0)


class TrialRefusalTests(Base):
    """M2 and MINOR 9: in a trial, Update, My agent website, Add an agent and Activate refuse with one line."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")[0], 0)
        self.world.ran.clear()

    def test_each_refuses_and_runs_nothing(self):
        for args in (["update"], ["update", "--again"], ["site"], ["site", "--plan"], ["add-agent", "x-agent", "X"],
                     ["activate"]):
            code, out = self.cli(*args, stdin="ABCD2345\n")
            self.assertEqual(code, 1, args)
            self.assertIn("switched off in a trial", out, args)
        self.assertEqual((self.world.ran, self.world.requests, self.world.spawned), ([], [], []))
        self.assertFalse((self.root / "x-agent").exists())

    def test_the_window_learns_there_is_no_update_button(self):
        code, out = self.cli("update", "--status", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["can_update"])
        self.assertEqual(self.world.requests, [])
        self.assertTrue(json.loads(self.cli("status", "--json")[1])["trial"])


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class FriendFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        self.key, self.public, _ = make_key()
        friend_files(self.root / "suite", self.public)
        write_part(self.root, "jarvis", running={"kind": "mutex", "value": "Local\\J"})
        self.world = FakeWorld()
        self.service = FakeService(self.world, self.key)

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, stdin=""):
        return run_cli(list(args), self.world, self.root, stdin=stdin)

    def test_a_trial_uses_no_pin(self):
        code, out = self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.world.requests, [])          # no activation, no check

    def test_deleting_both_pin_files_does_not_turn_it_into_an_open_copy(self):
        self.assertEqual(self.cli("activate", stdin="abcd-2345\n")[0], 0)
        self.assertEqual(json.loads((self.root / "data" / "install.json").read_text())["mode"], "friend")
        for name in ("activation_public.json", "invite.json"):
            (self.root / "suite" / name).unlink()
        with self.assertRaises(ModeError):
            make_ctx(self.root, self.world, self.root / "suite")
        code, out = self.cli("status")
        self.assertEqual(code, 2)
        self.assertIn("PIN files are missing", out)

    def test_an_open_copy_that_never_had_a_pin_still_works(self):
        for name in ("activation_public.json", "invite.json"):
            (self.root / "suite" / name).unlink()
        self.assertEqual(self.cli("status")[0], 0)

    def test_a_signed_update_without_a_platform_is_refused(self):
        packed = b"PK-not-really"
        policy = signing.read_policy(self.root / "suite")

        def reply(**body):
            full = {"v": 1, "kind": "suite-pack", "version": "20300101.000000", "label": "1.1",
                    "sha256": hashlib.sha256(packed).hexdigest(), "notes": "Fixes."}
            full.update(body)
            full = {k: v for k, v in full.items() if v is not None}
            return {"manifest": sign(self.key, full), "pack": base64.b64encode(packed).decode()}

        with self.assertRaises(updates.UpdateError):
            updates.verify_reply(policy, reply(), "windows")
        with self.assertRaises(updates.UpdateError):
            updates.verify_reply(policy, reply(platform="mac"), "windows")
        body, got = updates.verify_reply(policy, reply(platform="windows"), "windows")
        self.assertEqual((body["platform"], got), ("windows", packed))


class TaskExistsTests(unittest.TestCase):
    """MINOR 1: only Task Scheduler's own "not found" reads as absent; anything else is None and refuses."""

    def world(self, code, out):
        w = RealWorld.__new__(RealWorld)
        w.user, w.sid = "", ""
        w.platform = lambda: "windows"
        self.calls = []
        w.run = lambda argv, **k: (self.calls.append(argv), Ran(code, out))[1]
        return w

    def test_answers(self):
        self.assertIs(self.world(0, "yes\r\n").task_exists("Suite - jarvis"), True)
        self.assertIs(self.world(0, "no  -2147024894\r\n").task_exists("x"), False)
        self.assertIs(self.world(0, "no -2147352567 -2147024893").task_exists("x"), False)
        self.assertIsNone(self.world(0, "no -2147024891 -2147024891").task_exists("x"))    # access denied
        self.assertIsNone(self.world(0, "").task_exists("x"))
        self.assertIsNone(self.world(1, "yes").task_exists("x"))                            # PowerShell failed

    def test_a_quote_in_the_name_stays_inside_the_string(self):
        self.world(0, "no -2147024894").task_exists("O'Brien's task")
        self.assertIn("GetTask('O''Brien''s task')", self.calls[0][-1])

    def test_an_unknown_answer_registers_nothing(self):
        tmp = temp_root()
        try:
            root = Path(tmp.name)
            (root / "suite").mkdir()
            write_part(root, "jarvis", at_sign_in=True)
            w = FakeWorld()
            w.task_unknown.add("Suite Trial - jarvis")
            code, out = run_cli(["apply", "--trial", "--skip-setup", "--select", "jarvis"], w, root)
            self.assertEqual(code, 1)
            self.assertIn("could not say whether a task called 'Suite Trial - jarvis' already exists", out)
            self.assertEqual(w.tasks, {})
        finally:
            tmp.cleanup()


class SmallFixTests(Base):
    def test_trial_flag_fails_closed(self):
        (self.root / "data").mkdir()
        (self.root / "data" / "install.json").write_text("{damaged")
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.assertTrue(ctx.trial)
        ok, words = status.stop_part(ctx, ctx.part("jarvis"))
        self.assertFalse(ok)
        self.assertEqual(self.world.events, [])

    def test_skip_setup_also_skips_the_packages(self):
        code, out = self.cli("plan", "--json", "--select", "jarvis")
        self.assertTrue(any("deps:" in json.dumps(s) for s in json.loads(out)["steps"]), out)
        self.assertEqual(self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")[0], 0)
        self.assertFalse(any("pip" in r["argv"] for r in self.world.ran))

    def test_note_shortcut_takes_only_the_suites_own_names_and_folders(self):
        self.assertEqual(self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")[0], 0)
        good = [str(self.root / "Desktop" / "Suite Trial.lnk"),
                str(self.root / "Start Menu" / "Programs" / "Suite.lnk"),
                "C:\\Users\\someone\\OneDrive\\Desktop\\Suite.lnk"]
        bad = [str(self.root / "Desktop" / "Brave.lnk"), str(self.root / "Startup" / "Suite.lnk"),
               "C:\\Users\\someone\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\Jarvis.lnk"]
        for path in good:
            self.assertEqual(self.cli("note-shortcut", path)[0], 0, path)
        for path in bad:
            self.assertEqual(self.cli("note-shortcut", path)[0], 1, path)
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.assertEqual(status.shortcuts(ctx), good)

    def test_remove_never_deletes_an_old_recorded_path_outside_the_limits(self):
        self.assertEqual(self.cli("apply", "--trial", "--skip-setup", "--select", "jarvis")[0], 0)
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        his = str(self.root / "Startup" / "Jarvis.lnk")
        ctx.state.set_flag("shortcuts", [his])
        deleted = []
        self.world.delete_file = lambda p: deleted.append(p) or True
        self.cli("remove")
        self.assertEqual(deleted, [])


class TextTests(unittest.TestCase):
    """The installer, the window and the workflow only run on Windows; these read their text."""

    def test_the_trial_launcher_can_only_run_a_trial(self):
        text = (SUITE / "Install-Nova-Trial.cmd").read_text()
        runs = [line for line in text.splitlines() if "powershell" in line.lower() and not line.startswith("rem")]
        self.assertEqual(len(runs), 1)
        self.assertIn('Install-Suite.ps1" -Trial -NoKeys -SkipSetup %*', runs[0])
        self.assertNotIn("-Elevate", text.replace("rem ", ""))
        self.assertIn("fltmc", text)                       # an elevated window is refused
        self.assertTrue(text.isascii())
        pack = REPO / "suite-pack" / "build_pack.py"          # private: not in the public copy
        if pack.exists():
            self.assertIn('"Install-Nova-Trial.cmd"', pack.read_text())

    def test_the_installer_checks_before_it_copies_and_a_trial_uses_no_pin(self):
        text = (SUITE / "Install-Suite.ps1").read_text()
        main = text[text.index("# -Select a,b from cmd.exe"):]
        self.assertLess(main.index("preflight"), main.index("\nCopy-Pack\n"))
        self.assertIn('if ($code -ne 0) { Stop-Here "Nothing was installed and nothing on this PC was changed." }',
                      main)
        self.assertIn("if ($friendCopy -and -not $Trial)", main)
        self.assertLess(main.index("Suite activate"), main.index("Suite apply"))
        self.assertIn("if ($Trial -and $Update) { Stop-Here", main)
        self.assertIn("if ($Trial -and $Elevate) { Stop-Here", text)
        self.assertTrue(text.isascii())

    def test_the_window_has_no_stderr_redirect_and_hides_trial_buttons(self):
        text = (SUITE / "SuiteApp.ps1").read_text()
        code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
        self.assertNotIn("2>&1", code)
        self.assertIn('if ($s.trial) { $updateBtn.Visibility = "Collapsed" }', code)
        self.assertIn("$s.can_add_agent -and -not $s.trial", code)
        self.assertIn("$s.can_make_site -and -not $s.trial", code)
        self.assertTrue(text.isascii())

    def test_the_workflow_is_pinned_and_its_last_check_needs_the_refusal(self):
        for where in (REPO / ".publicoverlay" / ".github", REPO / ".github"):    # private repo, then the public copy
            path = where / "workflows" / "suite-windows.yml"
            if path.exists():
                break
        else:
            self.skipTest("no suite-windows.yml here")
        text = path.read_text()
        uses = re.findall(r"uses:\s*(\S+)", text)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"@[0-9a-f]{40}$")
        last = text[text.rindex("- name:"):]
        self.assertIn('-notmatch "Nova did not make it"', last)
        self.assertIn("if (Test-Path $other)", last)
        self.assertIn("switched off in a trial", text)

    def test_docs_no_longer_promise_stop_fallback_for_jarvis(self):
        design = REPO / "suite-pack" / "DESIGN.md"            # private: not in the public copy
        if design.exists():
            self.assertNotIn("with the old kill command as `stop_fallback`", design.read_text())
        self.assertNotIn("stop_fallback", json.loads((REPO / "suite.json").read_text()))


if __name__ == "__main__":
    unittest.main()
