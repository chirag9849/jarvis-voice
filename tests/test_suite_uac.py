"""The signed-in person when UAC runs the installer as another account (2026-12-02): the name and SID are noted before
elevation, handed to the elevated half as arguments, and used for the sign-in tasks, the keys (HKEY_USERS\\<SID>) and the
shortcuts. Python parts are tested here with fakes; the PowerShell is only checked for the plumbing (Windows tests it)."""
import ctypes
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from suite import cli, status
from suite.world import RealWorld, check_account

from tests.suite_fakes import FakeWorld, temp_root, write_part

ROOT = Path(__file__).resolve().parent.parent
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
USER = "LAPTOP\\Asha"


class AccountChecks(unittest.TestCase):
    def test_good_and_empty(self):
        self.assertEqual(check_account(USER, SID), (USER, SID))
        self.assertEqual(check_account("", ""), ("", ""))
        self.assertEqual(check_account("AzureAD\\a.b@x", "S-1-12-1-1-2-3-4"), ("AzureAD\\a.b@x", "S-1-12-1-1-2-3-4"))

    def test_one_without_the_other_is_refused(self):
        for args in ((USER, ""), ("", SID)):
            with self.assertRaises(ValueError):
                check_account(*args)

    def test_junk_is_refused(self):
        for user, sid in ((USER, "S-1-5"), (USER, "x" + SID), (USER, SID + "\\..\\x"), ("a<b", SID), ("a\nb", SID),
                          ("a&b", SID), ("x" * 300, SID), (USER, "HKEY_LOCAL_MACHINE")):
            with self.assertRaises(ValueError, msg=(user, sid)):
                check_account(user, sid)


class CliPassesTheAccount(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        write_part(self.root, "jarvis", at_sign_in=True)
        (self.root / "suite").mkdir()
        self.world = FakeWorld()
        self.made = []

    def tearDown(self):
        self.tmp.cleanup()

    def real(self, user, sid):
        self.made.append((user, sid))
        self.world.account = lambda: user or "DOMAIN\\admin"
        return self.world

    def run_cli(self, *args):
        with mock.patch.object(cli, "RealWorld", self.real):
            return cli.main(list(args), root=str(self.root), suite_dir=self.root / "suite")

    def test_user_and_sid_reach_the_world(self):
        self.run_cli("--user", USER, "--sid", SID, "parts")
        self.assertEqual(self.made, [(USER, SID)])

    def test_the_sign_in_task_is_made_for_that_user_not_the_administrator(self):
        self.world.run_hook = lambda argv, cwd, inp: self._venv(argv)
        code = self.run_cli("--user", USER, "--sid", SID, "apply", "--select", "jarvis")
        self.assertEqual(code, 0)
        xml = self.world.tasks["Suite - jarvis"]
        self.assertEqual(xml.count("<UserId>LAPTOP\\Asha</UserId>"), 2)       # the trigger and the principal
        self.assertNotIn("admin", xml)

    def _venv(self, argv):
        if argv[1:3] == ["-m", "venv"]:
            py = Path(argv[3]) / "Scripts" / "python.exe"
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("", encoding="utf-8")
            py.with_name("pythonw.exe").write_text("", encoding="utf-8")
        return None

    def test_fix_uses_the_same_account(self):
        ctx_world = self.world
        ctx_world.account = lambda: USER
        from suite.context import make_ctx
        ctx = make_ctx(self.root, ctx_world, self.root / "suite")
        ctx.state.record_install("windows", ["jarvis"], "3.12", ctx_world.now())
        seen = []
        with mock.patch.object(status, "build_plan", lambda *a, **k: seen.append(k.get("user")) or mock.MagicMock(
                steps=[], skipped=[], notes=[])):
            status.fix(ctx, "task:jarvis", lambda *_: None, lambda *_: None, lambda *_: None)
        self.assertEqual(seen, [USER])

    def test_a_bad_sid_stops_before_anything_is_done(self):
        said = []
        with mock.patch("builtins.print", side_effect=lambda *a, **k: said.append(" ".join(map(str, a)))):
            code = cli.main(["--user", USER, "--sid", "nope", "parts"], root=str(self.root),
                            suite_dir=self.root / "suite")
        self.assertEqual(code, 2)
        self.assertTrue(any("--sid" in s for s in said))

    def test_without_them_the_account_is_the_process_s_own(self):
        self.run_cli("parts")
        self.assertEqual(self.made, [("", "")])


class FakeWinreg(types.ModuleType):
    HKEY_CURRENT_USER, HKEY_USERS, HKEY_LOCAL_MACHINE = "HKCU", "HKU", "HKLM"
    KEY_READ, KEY_SET_VALUE, REG_SZ = 1, 2, 1

    def __init__(self):
        super().__init__("winreg")
        self.opened, self.created, self.set = [], [], []
        self.values = {}

    class _Key:
        def __init__(self, path): self.path = path
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def OpenKey(self, root, sub, reserved=0, access=0):
        self.opened.append((root, sub, access))
        return self._Key((root, sub))

    def CreateKeyEx(self, root, sub, reserved=0, access=0):
        self.created.append((root, sub, access))
        return self._Key((root, sub))

    def QueryValueEx(self, key, name):
        if (key.path, name) not in self.values:
            raise FileNotFoundError(name)
        return self.values[(key.path, name)], 1

    def SetValueEx(self, key, name, _r, _t, value):
        self.set.append((key.path, name, value))
        self.values[(key.path, name)] = value


class KeysGoToTheSignedInUser(unittest.TestCase):
    def setUp(self):
        self.reg = FakeWinreg()
        self.patches = [mock.patch.dict(sys.modules, {"winreg": self.reg}),
                        mock.patch.object(ctypes, "windll", mock.MagicMock(), create=True),
                        mock.patch("suite.world.platform_name", lambda: "windows"),
                        mock.patch.dict("os.environ", {}, clear=False)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_with_a_sid_the_key_is_written_and_read_under_hkey_users(self):
        world = RealWorld(USER, SID)
        world.set_user_env("ANTHROPIC_API_KEY", "k-123")
        self.assertEqual(self.reg.created, [("HKU", SID + "\\Environment", 2)])
        self.assertEqual(self.reg.set, [(("HKU", SID + "\\Environment"), "ANTHROPIC_API_KEY", "k-123")])
        self.assertEqual(world.get_user_env("ANTHROPIC_API_KEY"), "k-123")
        self.assertEqual(self.reg.opened[-1][:2], ("HKU", SID + "\\Environment"))
        import os
        self.assertNotIn("ANTHROPIC_API_KEY", os.environ)          # the administrator's own process is not the target

    def test_without_one_it_is_the_current_user_as_before(self):
        world = RealWorld()
        world.set_user_env("SOME_API_KEY", "v")
        self.assertEqual(self.reg.created, [("HKCU", "Environment", 2)])
        self.assertEqual(world.get_user_env("SOME_API_KEY"), "v")
        self.assertEqual(self.reg.opened[-1][:2], ("HKCU", "Environment"))

    def test_the_account_name(self):
        self.assertEqual(RealWorld(USER, SID).account(), USER)


class ScriptPlumbing(unittest.TestCase):
    """The installer halves must hand the account on. (The scripts themselves only run on Windows.)"""

    def setUp(self):
        self.ps1 = (ROOT / "suite" / "Install-Suite.ps1").read_text(encoding="ascii")
        self.cmd = (ROOT / "suite" / "Install-Suite.cmd").read_text(encoding="ascii")

    def test_the_cmd_does_not_start_an_elevated_cmd_with_lost_identity(self):
        self.assertIn("-Elevate", self.cmd)
        self.assertNotIn("-Verb RunAs", self.cmd)                  # elevation happens in the ps1, after the identity is noted

    def test_python_runs_in_the_install_folder(self):
        # "-m suite" needs the install folder as the working folder (-E ignores PYTHONPATH). Nothing set it, so a
        # double-clicked installer (working folder suite\) or its elevated half (System32) failed with "No module
        # named suite" at its first Suite command.
        body = self.ps1[self.ps1.index("# ---------------------------------------------------------------- the install"):]
        moved = body.index("Set-Location -LiteralPath $Target")
        self.assertLess(body.index("Copy-Pack"), moved)
        for first in ("Suite activate", "Suite apply"):
            self.assertLess(moved, body.index(first), first)
        # before the copy, the parts list and the preflight run from the unzipped pack (--root), never the target
        self.assertLess(body.index("Pack-Json parts --json"), body.index("\nCopy-Pack\n"))
        self.assertIn('-m suite --root $pack', self.ps1)
        app = (ROOT / "suite" / "SuiteApp.ps1").read_text(encoding="ascii")
        self.assertLess(app.index("Set-Location -LiteralPath $Root"), app.index("function Run-Suite"))

    def test_a_copy_of_one_apps_code_stops_before_anything_is_copied(self):
        # before Windows is asked for permission, and before any file is copied
        stop = self.ps1.index('(Join-Path $pack "pack_version.json")')
        self.assertLess(stop, self.ps1.index("if ($Elevate) {"))
        body = self.ps1[self.ps1.index("# ---------------------------------------------------------------- the install"):]
        self.assertLess(body.index("if (@($parts.parts).Count -eq 0) { Stop-Here $parts.hint }"), body.index("Ask-Parts"))

    def test_python_is_found_as_the_signed_in_person_before_elevating(self):
        # The elevated half may run as another administrator account, whose own per-user Python the sign-in tasks
        # (which run as the signed-in person) may not be able to read. Python is found or installed first, without
        # administrator rights, and passed on; the elevated half then uses only that one.
        elevate = self.ps1[self.ps1.index("if ($Elevate) {"):self.ps1.index("Add-Type -AssemblyName System.Windows.Forms")]
        self.assertLess(elevate.index("$found = Get-Python"), elevate.index("-Verb RunAs"))
        self.assertIn('"-PythonExe", (\'"\' + $found + \'"\')', elevate)
        find = self.ps1[self.ps1.index("function Find-Python"):self.ps1.index("function Get-Python")]
        self.assertIn("if (-not ($AsSid -and $PythonExe))", find)
        self.assertIn('@("py", "-3")', find)                     # a PC with only Python 3.14
        self.assertIn("WindowsApps", find)                         # Microsoft Store Python is never used
        self.assertIn("--scope user", self.ps1)

    def test_the_window_quotes_console_paths_and_handlers_see_the_script(self):
        # A ' in the profile path (C:\Users\O'Brien) ended the quoted path in the console command early. And
        # .GetNewClosure() runs a handler in a module of its own, which cannot see this script's functions.
        app = (ROOT / "suite" / "SuiteApp.ps1").read_text(encoding="ascii")
        self.assertNotIn("}.GetNewClosure()", app)
        line = app[app.index("function Run-InConsole"):app.index("$xaml")]
        self.assertIn("(Quote $Python)", line)
        self.assertIn("(Quote $Root)", line)
        self.assertNotIn("'$Python'", line)
        self.assertIn('Run-InConsole ("fix " + (Quote $checkId))', app)

    def test_the_ps1_notes_the_identity_before_elevating_and_passes_it_on(self):
        self.assertLess(self.ps1.index("WindowsIdentity]::GetCurrent()"), self.ps1.index("-Verb RunAs"))
        for word in ("-AsUser", "-AsSid", "$me.User.Value", "$me.Name"):
            self.assertIn(word, self.ps1)

    def test_every_suite_call_carries_user_and_sid(self):
        calls = re.findall(r"-m suite --root \$Target (\S+)", self.ps1)
        self.assertGreaterEqual(len(calls), 3)                     # Suite, Suite-Json, set-key
        self.assertTrue(all(c == "@acct" for c in calls), calls)
        self.assertIn('"--user", $AsUser, "--sid", $AsSid', self.ps1)

    def test_shortcuts_and_the_default_folder_follow_the_signed_in_user(self):
        self.assertNotIn('GetFolderPath("Desktop")) "Suite.lnk"', self.ps1)
        self.assertIn('User-Folder "Desktop"', self.ps1)
        self.assertIn("ProfileList", self.ps1)

    def test_ascii_only(self):
        for text in (self.ps1, self.cmd):
            self.assertTrue(all(ord(c) < 128 for c in text))


if __name__ == "__main__":
    unittest.main()
