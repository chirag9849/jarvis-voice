"""Every call to the operating system and the network goes through a World, so tests can swap in a fake.

RealWorld does the real thing (Windows first; the pieces that only exist on Windows are imported when used).
Nothing else in this package touches the registry, Task Scheduler, mutexes, processes or sockets.
"""
from __future__ import annotations

import hashlib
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
    """No answer at all (no internet, a timeout, a refused connection)."""


class World:
    """The interface. RealWorld below fills it in; tests write their own."""

    def platform(self) -> str: raise NotImplementedError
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
    def end_venv_processes(self, venv_dir: str) -> bool:
        """End every process whose program lives inside this folder (a part's own venv), with its children. True
        when nothing of it is left running. Never touches a program outside the folder."""
        raise NotImplementedError
    def delete_file(self, path: str) -> bool:
        """Delete one file (a shortcut this install made). True when it is gone."""
        raise NotImplementedError
    def http(self, method: str, url: str, body=None, headers=None, timeout=30, max_bytes=4 << 20) -> HttpReply:
        raise NotImplementedError
    def now(self) -> float: raise NotImplementedError
    def sleep(self, seconds: float) -> None: raise NotImplementedError


def platform_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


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
        return Ran(done.returncode, (done.stdout or "") + (done.stderr or ""))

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
                         creationflags=flags)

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

    # ---- the network
    def http(self, method, url, body=None, headers=None, timeout=30, max_bytes=4 << 20):
        request = urllib.request.Request(url, data=body, method=method, headers=dict(headers or {}))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return HttpReply(reply.status, reply.read(max_bytes + 1))
        except urllib.error.HTTPError as err:
            try:
                return HttpReply(err.code, err.read(64 * 1024))
            finally:
                err.close()
        except (OSError, ValueError) as err:       # URLError is an OSError; a bad address is a ValueError
            raise NetworkError(str(err)) from None

    def now(self):
        return time.time()

    def sleep(self, seconds):
        time.sleep(seconds)


def pc_hash(world: World, prefix: str = "suite-setup:") -> str:
    """A one-way hash of the PC's ID: the ID itself never leaves the PC."""
    return hashlib.sha256((prefix + world.machine_id()).encode("utf-8")).hexdigest()


def account_name() -> str:
    """DOMAIN\\user, the way Task Scheduler names the person who signs in."""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    domain = os.environ.get("USERDOMAIN") or ""
    return f"{domain}\\{user}" if domain and user else user
