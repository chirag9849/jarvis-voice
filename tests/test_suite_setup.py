"""Nova-Setup.exe, the one-file installer (private, in suite-pack/): the stub is compiled here and run with /check,
/picture, by calling its own start code, and double-clicked on a Windows desktop that is never shown, with a stand-in
installer and a profile folder of the test's own. Nothing is shown and nothing is installed. Skipped where suite-pack/
or Windows' C# compiler is not there."""
import base64
import ctypes
import hashlib
import importlib.util
import io
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import uuid
import zipfile
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "suite-pack" / "build_setup.py"
bs = None
if BUILD.is_file():
    spec = importlib.util.spec_from_file_location("suite_pack_build_setup", BUILD)
    bs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bs)

OK, DAMAGED, BAD_ENTRY, NOT_WRITABLE, NOT_EMPTY = 0, 2, 3, 5, 6                  # NovaSetup.cs, class SetupError
FILES = {"SuitePack/suite/Install-Suite.ps1": b"# pretend\r\n", "SuitePack/suite/nova.ico": bytes(range(256)) * 40,
         "SuitePack/jarvis/Équipe नमस्ते/a b.txt": "नमस्ते".encode("utf-8"), "SuitePack/agents/empty.txt": b""}


def zip_of(files: dict, folders=()) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in folders:
            zf.writestr(zipfile.ZipInfo(name, (2026, 1, 2, 3, 4, 6)), b"")
        for name, data in files.items():
            info = zipfile.ZipInfo(name, (2026, 1, 2, 3, 4, 6))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return out.getvalue()


# the installer a double-click starts, pretended: it notes its start, waits for "go", then has a window until "stop".
# It shows that window only on the test's own unseen desktop.
STAND_IN = r"""param([switch]$Window, [switch]$Probe)
if ($Probe) { exit 0 }
Add-Type -Name D -Namespace N -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetThreadDesktop(uint t); [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId(); [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern bool GetUserObjectInformation(IntPtr h, int i, System.Text.StringBuilder b, int n, out int need);'
$name = New-Object System.Text.StringBuilder 256
$need = 0
[void][N.D]::GetUserObjectInformation([N.D]::GetThreadDesktop([N.D]::GetCurrentThreadId()), 2, $name, 512, [ref]$need)
if ($name.ToString() -ne $env:NOVA_DESK) { exit 9 }
Add-Content -Encoding UTF8 -LiteralPath (Join-Path $env:NOVA_TEST "started.txt") ([string]$PID + "|" + $PSScriptRoot)
$until = (Get-Date).AddSeconds(150)
while (-not (Test-Path -LiteralPath (Join-Path $env:NOVA_TEST "go"))) {
    if ((Get-Date) -gt $until -or (Test-Path -LiteralPath (Join-Path $env:NOVA_TEST "stop"))) { exit 8 }
    Start-Sleep -Milliseconds 100
}
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object System.Windows.Forms.Form
$form.Text = "stand-in"
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 100
$timer.Add_Tick({ if ((Test-Path -LiteralPath (Join-Path $env:NOVA_TEST "stop")) -or (Get-Date) -gt $until) { $form.Close() } })
$timer.Start()
[void]$form.ShowDialog()
"""

# run on that desktop: writes down every word the starter's window shows, then closes it (process $Id). The window is
# found by its title: on an unseen desktop the process's "main window" is another, empty one
READ_AND_CLOSE = r"""param([int]$Id, [string]$Out)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -Namespace N -Name F -MemberDefinition '[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string c, string t);'
$p = Get-Process -Id $Id
$window = [Windows.Automation.AutomationElement]::FromHandle([N.F]::FindWindow([NullString]::Value, "Nova Setup"))
$all = $window.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
$all | ForEach-Object { $_.Current.Name } | Set-Content -Encoding UTF8 -LiteralPath $Out
while (-not $p.HasExited) { [void]$p.CloseMainWindow(); Start-Sleep -Milliseconds 200; $p.Refresh() }
"""


class HiddenDesktop:
    """A Windows desktop of the test's own that is never switched to: what runs on it, and its children, is not seen."""

    class Startup(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
                    ("title", wintypes.LPWSTR), ("numbers", wintypes.DWORD * 8), ("show", wintypes.WORD),
                    ("reserved2", wintypes.WORD), ("reserved3", ctypes.c_void_p), ("std", wintypes.HANDLE * 3)]

    class Started(ctypes.Structure):
        _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD),
                    ("tid", wintypes.DWORD)]

    def __init__(self, env: dict):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32.CreateDesktopW.restype = wintypes.HANDLE
        self.user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        self.kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        self.kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.name = "nova-test-" + uuid.uuid4().hex[:12]
        self.env = dict(env, NOVA_DESK=self.name)
        self.desk = self.user32.CreateDesktopW(self.name, None, None, 0, 0x10000000, None)     # GENERIC_ALL
        if not self.desk:
            raise ctypes.WinError(ctypes.get_last_error())
        self.running = []

    def start(self, command: str):
        startup = self.Startup(cb=ctypes.sizeof(self.Startup), desktop="winsta0\\" + self.name)
        made = self.Started()
        block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(self.env.items())) + "\0")
        # CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW
        if not self.kernel32.CreateProcessW(None, ctypes.create_unicode_buffer(command), None, None, False,
                                            0x400 | 0x08000000, block, None, ctypes.byref(startup), ctypes.byref(made)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.kernel32.CloseHandle(made.thread)
        self.running.append(made.process)
        return made

    def exit_code(self, made, seconds: float):
        """None while it still runs after that long."""
        if self.kernel32.WaitForSingleObject(made.process, int(seconds * 1000)) != 0:
            return None
        code = wintypes.DWORD()
        self.kernel32.GetExitCodeProcess(made.process, ctypes.byref(code))
        return code.value

    def close(self):
        for process in self.running:
            self.kernel32.TerminateProcess(process, 99)            # nothing for one that ended
            self.kernel32.WaitForSingleObject(process, 5000)
            self.kernel32.CloseHandle(process)
        self.user32.CloseDesktop(self.desk)


@unittest.skipUnless(bs is not None and bs.CSC.is_file(), "suite-pack/ or Windows' csc.exe is not here")
class SetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = tempfile.TemporaryDirectory()
        cls.stub_path = bs.compile_stub(Path(cls.built.name) / "Nova-Setup.exe")
        cls.stub = cls.stub_path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.built.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        # a user name with a space, an apostrophe and letters outside ASCII
        self.base = Path(tmp.name) / "Zoë O'Brien नम"
        self.base.mkdir()

    def exe(self, data: bytes, name="Nova-Setup (1).exe") -> Path:
        path = self.base / name
        path.write_bytes(data)
        return path

    def check(self, data: bytes, out: Path) -> int:
        return subprocess.run([str(self.exe(data)), "/check", str(out)], timeout=120).returncode

    def test_a_good_file_unpacks_identically(self):
        out = self.base / "out"
        self.assertEqual(self.check(bs.glue(self.stub, zip_of(FILES, folders=["SuitePack/data/"])), out), OK)
        got = {f.relative_to(out).as_posix(): f.read_bytes() for f in out.rglob("*") if f.is_file()}
        self.assertEqual(got, FILES)
        self.assertTrue((out / "SuitePack" / "data").is_dir())
        stamps = {f.stat().st_mtime for f in out.rglob("*") if f.is_file()}
        self.assertEqual(len(stamps), 1)                        # the zip's own time, not the time of unpacking
        self.assertEqual(time.localtime(stamps.pop())[:6], (2026, 1, 2, 3, 4, 6))

    def test_a_damaged_file_is_refused_and_leaves_nothing(self):
        whole = bs.glue(self.stub, zip_of(FILES))
        changed = bytearray(whole)
        changed[len(self.stub) + 40] ^= 1
        longer = bytearray(whole)
        longer[-40:-32] = struct.pack("<Q", 2 ** 62)            # a footer that claims more than the file has
        for name, data in (("cut", whole[:-1000]), ("changed byte", bytes(changed)), ("no footer", whole[:-48]),
                           ("no pack", self.stub), ("wrong length", bytes(longer))):
            with self.subTest(name):
                out = self.base / "out"
                self.assertEqual(self.check(data, out), DAMAGED)
                self.assertFalse(out.exists())

    def test_an_entry_that_leaves_the_folder_refuses_the_whole_pack(self):
        for bad in ("../evil.txt", "SuitePack/../../evil.txt", "SuitePack\\..\\..\\evil.txt", "/evil.txt",
                    str(self.base / "evil.txt"), "SuitePack/a.txt:stream", "../out2/evil.txt"):
            with self.subTest(bad):
                out = self.base / "out"
                info = zipfile.ZipInfo("x")
                info.filename = bad                             # ZipInfo() itself would tidy a backslash away
                raw = io.BytesIO()
                with zipfile.ZipFile(raw, "w") as zf:
                    zf.writestr("SuitePack/good.txt", b"good")
                    zf.writestr(info, b"evil")
                self.assertEqual(self.check(bs.glue(self.stub, raw.getvalue()), out), BAD_ENTRY)
                self.assertFalse(out.exists())                  # not even the good file before it
                self.assertEqual(list(self.base.rglob("evil.txt")), [])

    def test_check_never_writes_into_a_folder_that_holds_something(self):
        out = self.base / "out"
        out.mkdir()
        (out / "mine.txt").write_text("keep", encoding="utf-8")
        self.assertEqual(self.check(bs.glue(self.stub, zip_of(FILES)), out), NOT_EMPTY)
        self.assertEqual([f.name for f in out.iterdir()], ["mine.txt"])

    def test_it_is_a_window_program_with_an_icon_that_asks_for_no_administrator(self):
        data = self.stub
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        optional = pe + 24
        self.assertEqual(struct.unpack_from("<H", data, optional + 68)[0], 2)          # 2: no console; 3 is a console
        directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
        rva = struct.unpack_from("<I", data, directories + 2 * 8)[0]
        sections = optional + struct.unpack_from("<H", data, pe + 20)[0]
        for i in range(struct.unpack_from("<H", data, pe + 6)[0]):
            size, start, raw_size, raw = struct.unpack_from("<IIII", data, sections + i * 40 + 8)
            if start <= rva < start + max(size, raw_size):
                at = raw + rva - start
        named, numbered = struct.unpack_from("<HH", data, at + 12)
        kinds = {struct.unpack_from("<I", data, at + 16 + 8 * i)[0] for i in range(named + numbered)}
        self.assertLessEqual({3, 14, 16, 24}, kinds)            # icon, icon group, version, manifest
        self.assertIn(b'level="asInvoker"', data)
        self.assertIn(b"<dpiAware", data)
        for words in ("Nova Setup", "Nova", "ProductName", "FileDescription"):
            self.assertIn(words.encode("utf-16-le"), data)
        self.assertLess(len(data), 300_000)

    def test_the_pictures_are_drawn_light_and_dark(self):
        out = self.base / "pictures"
        self.assertEqual(subprocess.run([str(self.stub_path), "/picture", str(out)], timeout=120).returncode, 0)
        self.assertEqual(sorted(f.name for f in out.iterdir()),
                         ["setup-dark.png", "setup-error-dark.png", "setup-error-light.png", "setup-light.png"])
        self.assertEqual(len({f.read_bytes() for f in out.iterdir()}), 4)

    def call(self, script: str, **env) -> str:
        """Runs PowerShell with the stub's own class loaded: its start code, without its window."""
        head = ('$ErrorActionPreference = "Stop"; [Console]::OutputEncoding = [Text.Encoding]::UTF8; '
                "$nova = [Reflection.Assembly]::LoadFile($env:NOVA_EXE).GetType('Nova.Setup'); ")
        ran = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", head + script],
                             env=dict(os.environ, NOVA_EXE=str(self.stub_path), NOVA_DIR=str(self.base), **env),
                             capture_output=True, timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(ran.returncode, 0, ran.stderr.decode("utf-8", "replace"))
        return ran.stdout.decode("utf-8-sig", "replace").strip()

    def test_it_starts_the_installer_with_window_and_no_console(self):
        suite = self.base / "SuitePack" / "suite"
        suite.mkdir(parents=True)
        (suite / "Install-Suite.ps1").write_text(
            "param([switch]$Window, [switch]$Probe)\n"
            "Add-Type -Name W -Namespace N -MemberDefinition '[DllImport(\"kernel32.dll\")] public static extern IntPtr "
            "GetConsoleWindow(); [DllImport(\"user32.dll\")] public static extern bool IsWindowVisible(IntPtr w);'\n"
            "$seen = [N.W]::IsWindowVisible([N.W]::GetConsoleWindow())\n"
            '"$Window|$Probe|$seen|$PSScriptRoot|$([Environment]::CurrentDirectory)" | '
            "Set-Content -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot 'said.txt')\n", encoding="ascii")
        self.call("$p = $nova.GetMethod('Start').Invoke($null, @([string](Join-Path $env:NOVA_DIR 'SuitePack\\suite')));"
                  " $p.WaitForExit()")
        said = (suite / "said.txt").read_text(encoding="utf-8-sig").strip().split("|")
        self.assertEqual(said[:3], ["True", "False", "False"])          # -Window, and no console anybody could see
        self.assertTrue(os.path.samefile(said[3], suite))
        self.assertTrue(os.path.samefile(said[4], suite))

    def test_the_real_installers_first_look_passes_and_a_missing_file_is_said_in_plain_words(self):
        suite = self.base / "suite"
        shutil.copytree(ROOT / "suite", suite, ignore=shutil.ignore_patterns("__pycache__"))
        probe = ("try { [void]$nova.GetMethod('Probe').Invoke($null, @([string](Join-Path $env:NOVA_DIR 'suite'))); 'ok' }"
                 " catch { $e = $_.Exception.GetBaseException(); \"$($e.Code) $($e.Message)\" }")
        self.assertEqual(self.call(probe), "ok")
        (suite / "RunStep.ps1").unlink()
        said = self.call(probe)
        self.assertRegex(said, r"^7 One of Nova's files is missing: suite\\RunStep\.ps1")
        self.assertIn("antivirus", said)

    def test_an_old_note_of_a_running_window_is_not_believed(self):
        note = self.base / "running.txt"
        ask = ("$m = $nova.GetMethod('OpenAlready', [Reflection.BindingFlags]'NonPublic,Static');"
               " $m.Invoke($null, @([string](Join-Path $env:NOVA_DIR 'running.txt'), [IntPtr]::Zero))")
        self.assertEqual(self.call(ask), "False")                       # no note
        for words in ("nonsense", f"{os.getpid()} 1"):                  # a process id that Windows gave to another
            note.write_text(words, encoding="ascii")
            self.assertEqual(self.call(ask), "False", words)

    def test_a_slow_start_is_said_and_one_that_never_opens_is_ended_with_the_next_step(self):
        said = self.call(                                               # quarter seconds: a word at 2, an end at 4
            "$m = $nova.GetMethod('Wait', [Reflection.BindingFlags]'NonPublic,Static');"
            " $psi = New-Object Diagnostics.ProcessStartInfo 'powershell.exe', '-NoProfile -Command Start-Sleep 60';"
            " $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true; $p = [Diagnostics.Process]::Start($psi);"
            " $n = @{ still = 0 };"
            " try { [void]$m.Invoke($null, @($p.psobject.BaseObject, 2, 4, [Action[double]]{ }, [Action]{ $n.still++ }));"
            " 'no end' } catch { $e = $_.Exception.GetBaseException(); \"$($e.Code) $($e.Message)\" };"
            " $p.WaitForExit(10000); $n.still").splitlines()
        self.assertEqual(said, ["1 Nova did not open. Start Nova-Setup again. If it stays like this, send the person who "
                                "invited you a picture of this window.", "True", "1"])

    def test_what_windows_refuses_is_said_in_plain_words(self):
        said = self.call(
            "$m = $nova.GetMethod('Explain', [Reflection.BindingFlags]'NonPublic,Static');"
            " foreach ($e in (New-Object IO.IOException('x', -2147024784)), (New-Object IO.IOException('x', -2147024857)),"
            " (New-Object UnauthorizedAccessException), (New-Object IO.IOException('x', -2147024891)),"
            " (New-Object InvalidOperationException)) { $r = $m.Invoke($null, @($e.psobject.BaseObject));"
            " \"$($r.Code) $($r.Message)\" };"
            # a program Windows will not start at all, as under a rule of a work PC
            " $run = $nova.GetMethod('Run', [Reflection.BindingFlags]'NonPublic,Static');"
            " $no = Join-Path $env:NOVA_DIR 'not a program.exe'; Set-Content -LiteralPath $no 'x';"
            " try { [void]$run.Invoke($null, @((New-Object Diagnostics.ProcessStartInfo -Property @{FileName = $no;"
            " UseShellExecute = $false}).psobject.BaseObject)) }"
            " catch { $e = $_.Exception.GetBaseException(); \"$($e.Code) $($e.Message)\" }").splitlines()
        self.assertEqual([line.split(" ")[0] for line in said], ["4", "4", "5", "5", "1", "7"])
        self.assertIn("disk is full", said[0])
        self.assertIn("did not let Nova save", said[2])
        self.assertIn("does not allow Nova to run", said[5])

    def test_the_first_look_says_why_powershell_did_not_run_the_installer(self):
        suite = self.base / "suite"
        suite.mkdir()
        probe = ("try { [void]$nova.GetMethod('Probe').Invoke($null, @([string](Join-Path $env:NOVA_DIR 'suite'))); 'ok' }"
                 " catch { $e = $_.Exception.GetBaseException(); \"$($e.Code) $($e.Message)\" }")
        for script, words in (("[Console]::Error.WriteLine('running scripts is disabled'); exit 1", "does not allow Nova"),
                              ("exit 3", "does not allow Nova"),
                              ("Write-Host 'A rule of this PC.'; exit 3", "A rule of this PC.\nAsk the person who gave")):
            with self.subTest(script):
                (suite / "Install-Suite.ps1").write_text(script, encoding="ascii")
                said = self.call(probe).replace("\r", "")
                self.assertTrue(said.startswith("7 "), said)
                self.assertIn(words, said)

    def double_clicked(self):
        """The installer and a desktop to double-click it on, with a profile folder of the test's own."""
        profile = self.base / "profile"
        (profile / "AppData" / "Local").mkdir(parents=True)
        seen = self.call("[Environment]::GetFolderPath('LocalApplicationData')", USERPROFILE=str(profile))
        self.assertEqual(Path(seen), profile / "AppData" / "Local")     # never the real folder
        pack = {"SuitePack/suite/Install-Suite.ps1": STAND_IN.encode("ascii"), "SuitePack/jarvis/a.txt": b"a",
                "SuitePack/pack_version.json": b"{}"}
        exe = self.exe(bs.glue(self.stub, zip_of(pack)))
        desktop = HiddenDesktop(dict(os.environ, USERPROFILE=str(profile), NOVA_TEST=str(self.base)))
        self.addCleanup(desktop.close)
        self.addCleanup(self.stop_installers)                              # runs first: before the folders go
        temp = profile / "AppData" / "Local" / "Temp"
        temp.mkdir()
        return desktop, f'"{exe}"', temp / "Nova-Setup", pack

    def installers(self, at_least: int) -> list:
        """(process id, suite folder) of each stand-in installer that has started."""
        note = self.base / "started.txt"
        for _ in range(600):
            lines = note.read_text(encoding="utf-8-sig").split("\n") if note.is_file() else []
            found = [line.strip().split("|") for line in lines if "|" in line]
            if len(found) >= at_least:
                break
            time.sleep(0.1)
        return [(int(pid), Path(folder)) for pid, folder in found]

    def stop_installers(self):
        """The stand-ins are the stub's children, not ours: told to end, and waited for."""
        (self.base / "stop").touch()
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        for pid, _ in self.installers(0):
            process = kernel32.OpenProcess(0x00100000, False, pid)         # SYNCHRONIZE; none for one that ended
            if process:
                kernel32.WaitForSingleObject(process, 20000)
                kernel32.CloseHandle(process)

    def made_old(self, folder: Path):
        self.call("(Get-Item -LiteralPath $env:OLD).CreationTimeUtc = [DateTime]::UtcNow.AddDays(-2)", OLD=str(folder))

    def test_a_double_click_starts_one_installer_and_never_half_deletes_a_folder_in_use(self):
        desktop, exe, home, pack = self.double_clicked()
        over = home / "0ld00000" / "SuitePack"
        over.mkdir(parents=True)
        (over / "a.txt").write_text("over", encoding="ascii")
        self.made_old(over.parent)

        first = desktop.start(exe)
        self.assertEqual(len(self.installers(1)), 1)
        self.assertEqual(desktop.exit_code(desktop.start(exe), 30), OK)     # again while it works: nothing more
        self.assertIsNone(desktop.exit_code(first, 1))                      # no window of the installer's yet
        (self.base / "go").touch()
        self.assertEqual(desktop.exit_code(first, 30), OK)                  # it saw that window and closed
        (pid, suite), = self.installers(1)
        folder = suite.parent.parent
        self.assertEqual(folder.parent, home)
        self.assertFalse(over.parent.exists())                              # a day old and nobody's: gone
        self.assertEqual((home / "running.txt").read_text(encoding="ascii").split()[0], str(pid))
        again = desktop.start(exe)                                          # again with that window up
        self.assertIsNone(desktop.exit_code(again, 4))                      # it says why nothing new happens
        reader, shown = self.base / "read.ps1", self.base / "shown.txt"
        reader.write_text(READ_AND_CLOSE, encoding="ascii")
        closer = desktop.start(f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{reader}" {again.pid} "{shown}"')
        self.assertEqual(desktop.exit_code(again, 30), OK)
        self.assertEqual(desktop.exit_code(closer, 30), 0)
        self.assertIn("Nova is already open. Close it first to use this new file.", shown.read_text(encoding="utf-8-sig"))
        self.assertEqual(len(self.installers(1)), 1)

        # the note is lost (Windows cleaned Temp, or the window runs as administrator) and the window is a day old
        (home / "running.txt").unlink()
        self.made_old(folder)
        self.assertEqual(desktop.exit_code(desktop.start(exe), 60), OK)
        self.assertEqual(len(self.installers(2)), 2)
        whole = {f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()} if folder.is_dir() else set()
        self.assertEqual(whole, set(pack))

    def test_a_folder_it_cannot_write_is_said_in_the_window_and_stays_until_closed(self):
        desktop, exe, home, _ = self.double_clicked()
        home.write_text("a file where the folder should be", encoding="ascii")
        run = desktop.start(exe)
        self.assertIsNone(desktop.exit_code(run, 4))                        # the window with the words is up
        closer = desktop.start('powershell.exe -NoProfile -Command "$p = Get-Process -Id %d; '
                               'while (-not $p.HasExited) { [void]$p.CloseMainWindow(); Start-Sleep -Milliseconds 200; '
                               '$p.Refresh() }"' % run.pid)
        self.assertEqual(desktop.exit_code(run, 30), NOT_WRITABLE)
        self.assertEqual(desktop.exit_code(closer, 30), 0)
        self.assertEqual(self.installers(0), [])

    def test_the_workers_copy_of_the_stub_is_whole_and_from_these_sources(self):
        text = bs.STUB_JS.read_text(encoding="ascii")
        stub = base64.b64decode(re.search(r'SETUP_STUB_BASE64 = "([^"]+)"', text)[1], validate=True)
        self.assertEqual(stub[:2], b"MZ")
        self.assertEqual(len(stub), int(re.search(r"SETUP_STUB_SIZE = (\d+)", text)[1]))
        self.assertEqual(hashlib.sha256(stub).hexdigest(), re.search(r'SETUP_STUB_SHA256 = "(\w+)"', text)[1])
        self.assertIn(f"// source {bs.source_hash()}\n", text,
                      "NovaSetup.cs, its manifest or the icon changed: run python suite-pack/build_setup.py")


if __name__ == "__main__":
    unittest.main()
