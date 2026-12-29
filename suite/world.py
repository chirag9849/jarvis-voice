"""Every call to the operating system and the network goes through a World, so tests can swap in a fake.

RealWorld does the real thing (Windows first; the pieces that only exist on Windows are imported when used).
Nothing else in this package touches the registry, Task Scheduler, mutexes, processes or sockets.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


# The signed-in person, as the installer passes it on (see check_account). A SID looks like S-1-5-21-1-2-3-1001.
SID_RE = re.compile(r"S-1-\d{1,2}(-\d{1,10}){1,15}")
ACCOUNT_RE = re.compile(r"[^\x00-\x1f\x7f<>&|\"%^]{1,256}")


def check_account(user: str = "", sid: str = "") -> tuple[str, str]:
    """(user, sid) as given on the command line, or ValueError. Both or neither: a name without a SID could not say
    where the keys go, and a SID without a name could not say whose tasks to make."""
    user, sid = (user or "").strip(), (sid or "").strip()
    if bool(user) != bool(sid):
        raise ValueError("--user and --sid go together: give both or neither.")
    if user and (not ACCOUNT_RE.fullmatch(user) or not SID_RE.fullmatch(sid)):
        raise ValueError("--user must be the account name (DOMAIN\\name) and --sid its Windows SID (S-1-5-...).")
    return user, sid


@dataclass
class Ran:
    code: int
    out: str = ""


@dataclass
class HttpReply:
    status: int
    body: bytes = b""


class NetworkError(OSError):
    """No answer at all (no internet, a timeout, a refused connection). cert_failed: the server's certificate
    could not be checked (on a fresh Windows, a root certificate not fetched yet)."""

    def __init__(self, *args, cert_failed: bool = False):
        super().__init__(*args)
        self.cert_failed = cert_failed


# Browsers built on Chromium, the only kind an app can drive in the background (Firefox cannot be used that way).
CHROMIUM_EXES = ("chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe", "opera.exe", "chromium.exe")


def browser_exe(command: str) -> str:
    """The program in a Windows open command ('"C:\\...\\chrome.exe" --single-argument %1'), when it is a Chromium
    browser; else ""."""
    command = (command or "").strip()
    found = re.match(r'"([^"]+)"', command) or re.match(r"(.+?\.exe)(?=\s|$)", command, re.IGNORECASE)
    exe = found.group(1) if found else ""
    return exe if exe.replace("/", "\\").rsplit("\\", 1)[-1].lower() in CHROMIUM_EXES else ""


class World:
    """The interface. RealWorld below fills it in; tests write their own."""

    def platform(self) -> str: raise NotImplementedError
    def browser(self) -> str:
        """The Chromium browser an app can drive on this PC (its .exe): the default browser, else one that is installed.
        "" when there is none, or nobody can say."""
        return ""
    def account(self) -> str:
        """DOMAIN\\user of the person the sign-in tasks are for."""
        return account_name()
    def machine_id(self) -> str: raise NotImplementedError
    def python_exe(self) -> str: raise NotImplementedError
    def python_version(self) -> tuple: raise NotImplementedError
    def get_user_env(self, name: str): raise NotImplementedError
    def set_user_env(self, name: str, value: str) -> None: raise NotImplementedError
    def run(self, argv, cwd=None, input=None, timeout=None) -> Ran: raise NotImplementedError
    def run_live(self, argv, cwd=None) -> int: raise NotImplementedError
    def spawn(self, argv, cwd=None) -> None: raise NotImplementedError
    def mutex_exists(self, name: str) -> bool: raise NotImplementedError
    def event_signal(self, name: str) -> bool: raise NotImplementedError
    def port_open(self, port: int) -> bool: raise NotImplementedError
    def process_running(self, name: str) -> bool: raise NotImplementedError
    def task_register(self, name: str, xml: str) -> bool: raise NotImplementedError
    def task_remove(self, name: str) -> bool: raise NotImplementedError
    def task_exists(self, name: str) -> bool: raise NotImplementedError
    def task_xml(self, name: str) -> str:
        """The definition of a task, or "" when there is none or it cannot be read."""
        raise NotImplementedError
    def free_mb(self, folder: str):
        """Free space, in MB, on the disk of this folder (which may not exist yet), or None when nobody can say."""
        return None
    def end_venv_processes(self, venv_dir: str) -> bool:
        """End every process whose program lives inside this folder (a part's own venv), with its children. True
        when nothing of it is left running. Never touches a program outside the folder."""
        raise NotImplementedError
    def delete_file(self, path: str) -> bool:
        """Delete one file (a shortcut this install made). True when it is gone."""
        raise NotImplementedError
    def http(self, method: str, url: str, body=None, headers=None, timeout=30, max_bytes=4 << 20) -> HttpReply:
        raise NotImplementedError
    # ---- added 2026-12-10 for the friend-first window (remove, shortcuts, the Windows Settings entry)
    def delete_user_env(self, name: str) -> bool:
        """Delete one user environment variable (a key this Suite saved). True when it is gone."""
        raise NotImplementedError
    def delete_tree(self, path: str) -> bool:
        """Delete a folder and everything in it (a part's venv or folder inside the install). True when it is gone."""
        raise NotImplementedError
    def make_shortcut(self, path: str, target: str, arguments: str, workdir: str, icon: str,
                      description: str) -> bool:
        """Make (or replace) one .lnk file. True when it was saved."""
        raise NotImplementedError
    def uninstall_entry_set(self, name: str, values: dict) -> bool:
        """Write the Windows Settings > Apps entry for this user (HKCU ... Uninstall\\<name>), no administrator."""
        raise NotImplementedError
    def uninstall_entry_get(self, name: str):
        """The entry's values as a dict, or None when there is none."""
        raise NotImplementedError
    def uninstall_entry_remove(self, name: str) -> bool:
        raise NotImplementedError
    def delete_folder_later(self, folder: str) -> bool:
        """Start a short-lived helper that deletes this folder a few seconds after this process ends (the Suite's own
        files are in it). True when the helper started."""
        raise NotImplementedError

    def gpu_names(self) -> list:
        """The names of the graphics cards (Windows: Win32_VideoController; nvidia-smi as the second try). [] when
        none can be read."""
        raise NotImplementedError

    def vc_runtime_ok(self) -> bool:
        """The Microsoft Visual C++ runtime that native Python packages (onnxruntime) need is there. True where it
        does not apply."""
        return True

    def install_vc_runtime(self) -> tuple:
        """Download Microsoft's x64 redistributable, check Microsoft signed it, run it quietly. (ok, what it said)."""
        return False, "This PC cannot install the Microsoft Visual C++ runtime from here."

    def notify(self, icon: str, xml: str, command: str) -> bool:
        """One Windows notification under Nova's name and logo; command is what its "Update now" button runs."""
        return False
    def notify_forget(self) -> None:
        """Take away what notify registered."""
    def open_page(self, url: str) -> bool:
        """Open a local page (http://127.0.0.1:...) in the default browser."""
        raise NotImplementedError
    def now(self) -> float: raise NotImplementedError
    def sleep(self, seconds: float) -> None: raise NotImplementedError


def has_nvidia(world) -> bool:
    """True when this PC has an NVIDIA graphics card (the "nvidia" show_if of a part's option). An unreadable list
    counts as no card: the option stays hidden rather than offered to a PC that cannot run it."""
    try:
        return any("nvidia" in str(n).lower() for n in world.gpu_names())
    except (NotImplementedError, OSError, ValueError):
        return False


def platform_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


# "Nova.Window" is the window's own taskbar id (SuiteApp.ps1), so both are one "Nova" to Windows
NOTIFY_APP = r"Software\Classes\AppUserModelId\Nova.Window"
NOTIFY_LINK = r"Software\Classes\nova-update"          # notice.LINK
# The notification itself travels in an environment variable, never inside the command text
TOAST_SCRIPT = ("$ErrorActionPreference = 'Stop'; "
                "$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                "ContentType = WindowsRuntime]; "
                "$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime]; "
                "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml($env:SUITE_TOAST); "
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Nova.Window').Show("
                "(New-Object Windows.UI.Notifications.ToastNotification $x)); 'ok'")


class RealWorld(World):
    def __init__(self, user: str = "", sid: str = ""):
        """user and sid: the person who is signed in, when this runs elevated under another account (UAC asked for an
        administrator's password). Without them it is the account running this process."""
        self.user, self.sid = check_account(user, sid)

    def account(self) -> str:
        return self.user or account_name()

    def _env_key(self, access, create=False):
        """The registry key of the signed-in person's environment: HKEY_USERS\\<SID> when the account was passed on
        (the elevated process's own HKEY_CURRENT_USER is the administrator's), else HKEY_CURRENT_USER."""
        import winreg
        root, sub = (winreg.HKEY_USERS, self.sid + "\\Environment") if self.sid else (winreg.HKEY_CURRENT_USER,
                                                                                      "Environment")
        return (winreg.CreateKeyEx if create else winreg.OpenKey)(root, sub, 0, access)

    def platform(self) -> str:
        return platform_name()

    def machine_id(self) -> str:
        """The PC's own ID (never sent as it is: the caller hashes it)."""
        plat = self.platform()
        if plat == "windows":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                return str(winreg.QueryValueEx(key, "MachineGuid")[0])
        if plat == "mac":
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True,
                                 check=False).stdout
            for line in out.splitlines():
                if "IOPlatformUUID" in line:
                    return line.split('"')[-2]
        try:
            return Path("/etc/machine-id").read_text(encoding="ascii").strip()
        except OSError:
            raise OSError("This system gave no ID for this PC.") from None

    def python_exe(self) -> str:
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            exe = exe.with_name("python.exe")
        return str(exe)

    def python_version(self) -> tuple:
        return tuple(sys.version_info[:3])

    # ---- the browser
    def browser(self):
        if self.platform() != "windows":
            return ""
        import winreg

        def read(hive, path, name=""):
            try:
                with winreg.OpenKey(hive, path) as key:
                    return str(winreg.QueryValueEx(key, name)[0] or "")
            except OSError:
                return ""
        prog = read(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice", "ProgId")
        tries = [read(winreg.HKEY_CLASSES_ROOT, prog + r"\shell\open\command")] if prog else []
        for exe in CHROMIUM_EXES:
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                tries.append(read(hive, "Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe))
        for command in tries:
            exe = browser_exe(command)
            if exe and os.path.isfile(exe):
                return exe
        return ""

    # ---- user environment variables (where the keys are kept)
    def get_user_env(self, name):
        if self.platform() == "windows":
            import winreg
            try:
                with self._env_key(winreg.KEY_READ) as key:
                    value = winreg.QueryValueEx(key, name)[0]
                    return str(value) if value else None
            except OSError:
                return None
        return os.environ.get(name) or None

    def set_user_env(self, name, value):
        if not self.sid:
            os.environ[name] = value
        if self.platform() != "windows":
            raise OSError("Saving a key as a user setting is only done on Windows. Set it in your shell profile.")
        import ctypes
        import winreg
        with self._env_key(winreg.KEY_SET_VALUE, create=True) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        # tell running programs (Explorer) that the settings changed, so new windows see the key
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, ctypes.byref(result))

    # ---- running things
    @staticmethod
    def _find(argv):
        """npx and npm are .cmd files on Windows: give the full path so they start without a shell."""
        argv = list(argv)
        if not os.path.isabs(argv[0]):
            argv[0] = shutil.which(argv[0]) or argv[0]
        return argv

    def run(self, argv, cwd=None, input=None, timeout=None):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        argv = self._find(argv)
        try:
            done = subprocess.run(list(argv), cwd=cwd, input=input, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout, check=False,
                                  creationflags=flags)
        except FileNotFoundError:
            return Ran(127, f"{argv[0]}: not found")
        except subprocess.TimeoutExpired:
            return Ran(124, "timed out")
        except OSError as err:
            # Windows would not start it: an antivirus (WinError 225), a rule of the PC (1260, 4551), no permission (5)
            # or a program that asks for an administrator (740). One failed step, never the end of the whole install.
            return Ran(getattr(err, "winerror", None) or 126, f"{argv[0]} could not be started: {err}")
        return Ran(done.returncode, (done.stdout or "") + (done.stderr or ""))

    def gpu_names(self):
        names: list = []
        if sys.platform.startswith("win"):
            ran = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                            "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"], timeout=30)
            if ran.code == 0:
                names = [ln.strip() for ln in ran.out.splitlines() if ln.strip()]
        if not any("nvidia" in n.lower() for n in names) and shutil.which("nvidia-smi"):
            ran = self.run(["nvidia-smi", "-L"], timeout=20)
            if ran.code == 0:
                names += [ln.strip() for ln in ran.out.splitlines() if ln.strip().startswith("GPU")]
        return names

    def run_live(self, argv, cwd=None):
        """Run in this console, so the person sees and answers what the tool prints (a browser sign-in)."""
        try:
            return subprocess.call(self._find(argv), cwd=cwd)
        except FileNotFoundError:
            return 127

    def spawn(self, argv, cwd=None):
        quiet = subprocess.DEVNULL
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "DETACHED_PROCESS", 0))
        subprocess.Popen(list(argv), cwd=cwd, stdin=quiet, stdout=quiet, stderr=quiet, close_fds=True,
                         creationflags=flags, env=self._fresh_env())

    def _fresh_env(self):
        """This program's environment with the person's own settings as Windows has them now. The window was opened before
        the keys were typed, so an app it starts would not see them until the next sign-in."""
        env = dict(os.environ)
        if self.platform() != "windows" or self.sid:
            return env
        import winreg
        try:
            with self._env_key(winreg.KEY_READ) as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    name, value, kind = winreg.EnumValue(key, i)
                    if kind == winreg.REG_SZ and name.upper() not in ("PATH", "TEMP", "TMP"):
                        env[name] = str(value)
        except OSError:
            pass
        return env

    # ---- named Windows objects
    def mutex_exists(self, name):
        if self.platform() != "windows":
            return False
        import ctypes
        handle = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, name)    # SYNCHRONIZE
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        return bool(handle)

    def event_signal(self, name):
        if self.platform() != "windows":
            return False
        import ctypes
        handle = ctypes.windll.kernel32.OpenEventW(0x0002, False, name)        # EVENT_MODIFY_STATE
        if not handle:
            return False
        try:
            return bool(ctypes.windll.kernel32.SetEvent(handle))
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)

    def port_open(self, port):
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
                return True
        except OSError:
            return False

    def process_running(self, name):
        if self.platform() == "windows":
            out = self.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"], timeout=15).out
            return name.lower() in out.lower()
        return self.run(["pgrep", "-x", name], timeout=15).code == 0

    # the programs a venv runs: its own python.exe / pythonw.exe is a launcher, and the real Python it starts (the
    # base install's python.exe / pythonw.exe) is its direct child, outside the folder
    PYTHONS = ("python.exe", "pythonw.exe")

    def end_venv_processes(self, venv_dir):
        if self.platform() != "windows":
            return False
        import ntpath                                  # Windows paths, also when this is tested on Linux
        folder = ntpath.normcase(ntpath.normpath(venv_dir)).rstrip("\\") + "\\"
        # pid, parent pid and program path of every process, read with CIM (no command line is trusted); the folder
        # match is done here. UTF-8 output, so a folder with non-English letters still matches (check 2026-12-04).
        ran = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
                        "ForEach-Object { \"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.ExecutablePath)\" }"],
                       timeout=60)
        if ran.code != 0:
            return False
        rows = []
        for line in ran.out.splitlines():
            pid, _, rest = line.partition("\t")
            ppid, _, exe = rest.partition("\t")
            if pid.strip().isdigit():
                rows.append((pid.strip(), ppid.strip(), exe.strip()))
        inside = [pid for pid, _, exe in rows
                  if exe and ntpath.normcase(ntpath.normpath(exe)).startswith(folder)]
        # the launcher's own Python child only. Never /T: the part's Python may have started a browser, Spotify or
        # Second Brain, and those are the person's (check 2026-12-04).
        children = [pid for pid, ppid, exe in rows
                    if ppid in inside and pid not in inside and ntpath.basename(exe).lower() in self.PYTHONS]
        ok = True
        for pid in children + inside:
            ok = self.run(["taskkill", "/PID", pid, "/F"], timeout=30).code == 0 and ok
        return ok

    def delete_file(self, path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True

    def delete_user_env(self, name):
        if not self.sid:
            os.environ.pop(name, None)
        if self.platform() != "windows":
            return False
        import ctypes
        import winreg
        try:
            with self._env_key(winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, ctypes.byref(result))
        return True

    def delete_tree(self, path):
        import stat

        def again(func, target, _info):
            try:
                os.chmod(target, stat.S_IWRITE)      # a read-only file (git objects, some packages) is made writable
                func(target)
            except OSError:
                pass
        if not os.path.exists(path):
            return True
        shutil.rmtree(path, onerror=again)
        return not os.path.exists(path)

    def make_shortcut(self, path, target, arguments, workdir, icon, description):
        if self.platform() != "windows":
            return False
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # the values travel in environment variables, never inside the command text, so no path can break the quoting
        env = dict(os.environ, SUITE_LNK=path, SUITE_TARGET=target, SUITE_ARGS=arguments or "", SUITE_DIR=workdir or "",
                   SUITE_ICON=icon or "", SUITE_DESC=description or "")
        link = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:SUITE_LNK)"
        helper = Path(__file__).resolve().parent / "ShellLink.ps1"
        if helper.is_file() and not "".join((path, target, arguments or "", workdir or "", icon or "")).isascii():
            # WScript.Shell keeps a shortcut in the PC's ANSI code page: a user name in Hindi gave no shortcut at all
            env["SUITE_LINK_HELPER"] = str(helper)
            link = ". $env:SUITE_LINK_HELPER; $s = Get-SuiteLink $env:SUITE_LNK"
            allow = ["-ExecutionPolicy", "Bypass"]           # for this one call: the helper is a script file
        else:
            allow = []
            link = "$s = " + link
        script = (link + "; "
                  "$s.TargetPath = $env:SUITE_TARGET; $s.Arguments = $env:SUITE_ARGS; "
                  "$s.WorkingDirectory = $env:SUITE_DIR; $s.Description = $env:SUITE_DESC; "
                  "if ($env:SUITE_ICON) { $s.IconLocation = $env:SUITE_ICON + ',0' }; $s.Save(); 'ok'")
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", *allow, "-Command", script], env=env,
                                  capture_output=True, text=True, timeout=60, check=False,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0 and (done.stdout or "").strip().endswith("ok")

    UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"

    def _uninstall_key(self, name, access, create=False):
        import winreg
        sub = self.UNINSTALL_KEY + "\\" + name
        root = winreg.HKEY_USERS if self.sid else winreg.HKEY_CURRENT_USER
        if self.sid:
            sub = self.sid + "\\" + sub
        return (winreg.CreateKeyEx if create else winreg.OpenKey)(root, sub, 0, access)

    def uninstall_entry_set(self, name, values):
        if self.platform() != "windows":
            return False
        import winreg
        try:
            with self._uninstall_key(name, winreg.KEY_SET_VALUE, create=True) as key:
                for k, v in values.items():
                    if isinstance(v, bool) or isinstance(v, int):
                        winreg.SetValueEx(key, k, 0, winreg.REG_DWORD, int(v))
                    else:
                        winreg.SetValueEx(key, k, 0, winreg.REG_SZ, str(v))
        except OSError:
            return False
        return True

    def uninstall_entry_get(self, name):
        if self.platform() != "windows":
            return None
        import winreg
        try:
            with self._uninstall_key(name, winreg.KEY_READ) as key:
                out, i = {}, 0
                while True:
                    try:
                        k, v, _ = winreg.EnumValue(key, i)
                    except OSError:
                        return out
                    out[k] = v
                    i += 1
        except OSError:
            return None

    def uninstall_entry_remove(self, name):
        if self.platform() != "windows":
            return False
        import winreg
        root = winreg.HKEY_USERS if self.sid else winreg.HKEY_CURRENT_USER
        sub = (self.sid + "\\" if self.sid else "") + self.UNINSTALL_KEY + "\\" + name
        try:
            winreg.DeleteKey(root, sub)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True

    def notify(self, icon, xml, command):
        if self.platform() != "windows":
            return False
        import winreg
        # Windows takes the notification's name and logo, and what a button runs, from this person's own registry.
        # No "%1" in the command: nothing that opens the link can add words to it.
        keys = {NOTIFY_APP: {"DisplayName": "Nova", "IconUri": icon},
                NOTIFY_LINK: {"": "URL:Nova update", "URL Protocol": ""},
                NOTIFY_LINK + r"\shell\open\command": {"": command}}
        try:
            for sub, values in keys.items():
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_SET_VALUE) as key:
                    for name, value in values.items():
                        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", TOAST_SCRIPT],
                                  env=dict(os.environ, SUITE_TOAST=xml), capture_output=True, text=True, timeout=60,
                                  check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0 and (done.stdout or "").strip().endswith("ok")

    def notify_forget(self):
        if self.platform() != "windows":
            return
        import winreg
        root = winreg.HKEY_USERS if self.sid else winreg.HKEY_CURRENT_USER
        for sub in (NOTIFY_APP, NOTIFY_LINK + r"\shell\open\command", NOTIFY_LINK + r"\shell\open",
                    NOTIFY_LINK + r"\shell", NOTIFY_LINK):
            try:
                winreg.DeleteKey(root, (self.sid + "\\" if self.sid else "") + sub)
            except OSError:
                pass                    # never registered

    def open_page(self, url):
        import webbrowser
        try:
            return bool(webbrowser.open(url))
        except Exception:                 # noqa: BLE001 - no browser is a plain "no"
            return False

    def delete_folder_later(self, folder):
        if self.platform() != "windows" or not safe_cleanup_folder(folder):
            return False
        # cmd waits about four seconds (ping), then deletes the folder; the window and this Python are gone by then. A
        # second try follows for a file something (an antivirus) still held.
        # One string, not a list: Python would write the quotes round the folder as \", which cmd does not know, so the
        # folder stayed (21 Dec 2026). With /s cmd takes off the first and last quote and runs the rest as it is.
        wait, delete = "ping -n 5 127.0.0.1 >nul", f'rmdir /s /q "{folder}"'
        line = f'cmd.exe /d /s /c "{wait} & {delete} & if exist "{folder}" ({wait} & {delete})"'
        quiet = subprocess.DEVNULL
        try:
            subprocess.Popen(line, cwd=os.environ.get("TEMP") or None, stdin=quiet, stdout=quiet, stderr=quiet,
                             close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except OSError:
            return False
        return True

    # ---- Task Scheduler
    def task_register(self, name, xml):
        if self.platform() != "windows":
            return False
        handle, temp = tempfile.mkstemp(suffix=".xml", prefix="suite-task-")
        os.close(handle)
        try:
            Path(temp).write_text(xml, encoding="utf-16")          # schtasks wants UTF-16 for /XML
            return self.run(["schtasks", "/Create", "/TN", name, "/XML", temp, "/F"], timeout=60).code == 0
        finally:
            try:
                os.unlink(temp)
            except OSError:
                pass

    def task_remove(self, name):
        if self.platform() != "windows":
            return False
        return self.run(["schtasks", "/Delete", "/TN", name, "/F"], timeout=60).code == 0

    # Task Scheduler's own answer for "no such task" (0x80070002 file, 0x80070003 path), in any Windows language
    _NO_TASK = ("-2147024894", "-2147024893")

    def task_exists(self, name):
        """True, False, or None when Windows could not say (access denied, a timeout): the caller must then refuse,
        never overwrite (check 2026-12-04: any error used to read as "no such task")."""
        if self.platform() != "windows":
            return False
        quoted = "'" + str(name).replace("'", "''") + "'"
        ran = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "$s = New-Object -ComObject Schedule.Service; $s.Connect(); "
                        f"try {{ $null = $s.GetFolder('\\').GetTask({quoted}); 'yes' }} "
                        "catch { 'no ' + $_.Exception.InnerException.HResult + ' ' + $_.Exception.HResult }"],
                       timeout=60)
        words = (ran.out or "").split()
        if ran.code != 0 or not words:
            return None
        if words[0] == "yes":
            return True
        if words[0] == "no" and any(w in self._NO_TASK for w in words[1:]):
            return False
        return None

    def task_xml(self, name):
        if self.platform() != "windows":
            return ""
        quoted = "'" + str(name).replace("'", "''") + "'"
        ran = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                        "$s = New-Object -ComObject Schedule.Service; $s.Connect(); "
                        f"$s.GetFolder('\\').GetTask({quoted}).Xml"], timeout=60)
        return ran.out if ran.code == 0 else ""

    def free_mb(self, folder):
        path = Path(folder)
        for here in (path, *path.parents):
            try:
                return int(shutil.disk_usage(here).free >> 20)
            except FileNotFoundError:
                continue
            except OSError:
                return None
        return None

    # ---- the network
    def http(self, method, url, body=None, headers=None, timeout=30, max_bytes=4 << 20):
        return self._with_root(url, lambda: self._http_once(method, url, body, headers, timeout, max_bytes))

    def _with_root(self, url, call):
        """call(), tried up to three times while the server's certificate can't be checked. A fresh Windows holds only a
        few root certificates and fetches the rest when Windows' own web code first needs one; Python only checks against
        what is there (Sandbox, 2026-12-10). One such fetch is not always enough (Sandbox, 2026-12-29)."""
        for wait in (0, 3, None):
            try:
                return call()
            except NetworkError as err:
                if wait is None or not (err.cert_failed and self.platform() == "windows"):
                    raise
            self._fetch_root(url)
            self.sleep(wait)

    def _http_once(self, method, url, body, headers, timeout, max_bytes):
        request = urllib.request.Request(url, data=body, method=method, headers=dict(headers or {}))
        try:
            with _open(request, timeout) as reply:
                body = reply.read(max_bytes + 1)
                if len(body) <= max_bytes and _cut_short(reply):
                    raise NetworkError("the connection was cut half way")
                return HttpReply(reply.status, body)
        except urllib.error.HTTPError as err:
            try:
                return HttpReply(err.code, err.read(64 * 1024))
            finally:
                err.close()
        except NetworkError:
            raise
        except (OSError, ValueError, http.client.HTTPException) as err:
            # URLError is an OSError; a bad address is a ValueError; an answer cut half way (IncompleteRead) is neither
            raise NetworkError(str(err), cert_failed=cert_failed(err)) from None

    def _fetch_root(self, url) -> None:
        """Ask Windows to reach the site once (its own web code fetches a missing root certificate). Only the
        site's https address is passed, as one quoted argument."""
        origin = https_origin(url)
        if origin is None:
            return
        quoted = "'" + origin.replace("'", "''") + "'"
        self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                  "$ProgressPreference = 'SilentlyContinue'; "
                  f"$null = Invoke-WebRequest -UseBasicParsing -Method Head -TimeoutSec 20 -Uri {quoted}"], timeout=40)

    # ---- the Microsoft Visual C++ runtime (Sandbox pass 2, 2026-12-10)
    def vc_runtime_ok(self):
        if self.platform() != "windows":
            return True
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return all((system / name).is_file() for name in VC_RUNTIME_FILES)

    def install_vc_runtime(self):
        folder = Path(tempfile.mkdtemp(prefix="suite-vc-"))
        exe = folder / "vc_redist.x64.exe"
        try:
            self._with_root(VC_RUNTIME_URL, lambda: self._download(VC_RUNTIME_URL, exe, 80 << 20))
            quoted = "'" + str(exe).replace("'", "''") + "'"
            sig = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            f"$s = Get-AuthenticodeSignature -LiteralPath {quoted}; "
                            "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=Microsoft Corporation') "
                            "{ 'ok' } else { 'no' }"], timeout=60)
            if sig.code != 0 or (sig.out or "").strip() != "ok":
                return False, "The downloaded file is not signed by Microsoft, so it was not run."
            code = self.run([str(exe), "/install", "/quiet", "/norestart"], timeout=900).code
            if code == 740:
                # not elevated: the installer needs administrator rights, so Windows asks the person
                ran = self.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                f"try {{ $p = Start-Process -FilePath {quoted} -ArgumentList '/install','/quiet','/norestart' "
                                "-Verb RunAs -Wait -PassThru; exit $p.ExitCode } catch { exit 1602 }"], timeout=900)
                code = ran.code
            if vc_exit_ok(code):
                return True, ""
            if code == 1602:
                return False, "Windows did not get permission to install it."
            return False, f"The Microsoft installer stopped with code {code}."
        except NetworkError as err:
            return False, f"The download did not work: {err}"
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _download(self, url, path, max_bytes):
        """Save one file (redirects followed) to path, at most max_bytes."""
        try:
            with _open(urllib.request.Request(url), 60) as reply, open(path, "wb") as out:
                got = 0
                while True:
                    chunk = reply.read(1 << 20)
                    if not chunk:
                        if _cut_short(reply):
                            raise NetworkError("the connection was cut half way")
                        break
                    got += len(chunk)
                    if got > max_bytes:
                        raise NetworkError("the file is larger than expected")
                    out.write(chunk)
        except NetworkError:
            raise
        except (OSError, ValueError, http.client.HTTPException) as err:
            raise NetworkError(str(err), cert_failed=cert_failed(err)) from None

    def now(self):
        return time.time()

    def sleep(self, seconds):
        time.sleep(seconds)


def _open(request, timeout):
    """urlopen with the certificates Windows holds right now. Without a context of its own urlopen keeps the list from
    its first call for as long as the program runs, so a root that _fetch_root just brought in was never seen (clean PC
    practice, 2026-12-25)."""
    import ssl
    return urllib.request.urlopen(request, timeout=timeout, context=ssl.create_default_context())


def _cut_short(reply) -> bool:
    """True when the server said how long the answer is and less than that arrived: Python's read returns the short
    part without an error (a slow or dropping connection)."""
    left = getattr(reply, "length", None)
    return isinstance(left, int) and left > 0


VC_RUNTIME_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
VC_RUNTIME_FILES = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def vc_exit_ok(code: int) -> bool:
    """0 done, 3010 done and a restart is due, 1638 a newer copy is already there."""
    return code in (0, 3010, 1638)


def cert_failed(err) -> bool:
    """True when an HTTPS call failed because the server's certificate could not be checked."""
    import ssl
    reason = getattr(err, "reason", err)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(err)


def https_origin(url) -> str | None:
    """https://host[:port]/ of a URL, or None for anything else (only a plain https address is ever passed on)."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(str(url))
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or not host or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        return None
    return f"https://{host}:{port}/" if port else f"https://{host}/"


def safe_cleanup_folder(folder) -> bool:
    """A folder the later delete may take: a full path, at least two folders below a drive, and no character that cmd
    reads as a command (the path goes into one cmd line)."""
    import ntpath
    text = str(folder or "")
    if not text or re.search(r'["%&|<>^!\x00-\x1f]', text):
        return False
    drive, rest = ntpath.splitdrive(ntpath.normpath(text))
    if not drive or len([p for p in rest.split("\\") if p]) < 2:
        return False
    return True


def pc_hash(world: World, prefix: str = "suite-setup:") -> str:
    """A one-way hash of the PC's ID: the ID itself never leaves the PC."""
    return hashlib.sha256((prefix + world.machine_id()).encode("utf-8")).hexdigest()


def account_name() -> str:
    """DOMAIN\\user, the way Task Scheduler names the person who signs in."""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    domain = os.environ.get("USERDOMAIN") or ""
    return f"{domain}\\{user}" if domain and user else user
