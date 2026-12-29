"""Start Jarvis when he signs in to Windows (design note: "This app should
open by default in startup.").

How: a "Jarvis" shortcut in his Startup folder (Task Manager > Startup apps lists it and
can turn it off) runs `pythonw -m jarvis --startup`. With --startup, Jarvis first waits a
little for the sign-in to settle, for his mic (a USB webcam) to show up and for the
network, so it doesn't start on the wrong mic or before Claude can be reached. A Jarvis already running (he double-clicked the desktop icon
meanwhile) makes this one leave quietly. "Shut down" still turns Jarvis off until he
starts it by hand or signs in again (a design rule): nothing here restarts it.

The shortcut must be written from outside the Claude app: inside its app package,
writes to AppData (the Startup folder is in it) go to a private copy Windows never
reads ("Mistakes not to repeat"). `install` refuses there.

    python -m jarvis.autostart on | off | status [--report FILE]
"""
from __future__ import annotations

import argparse
import ctypes
import logging
import os
import socket
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger("jarvis")

ROOT = Path(__file__).resolve().parent.parent
NAME = "Jarvis.lnk"
ARGS = "-m jarvis --startup"
ICON = ROOT / "assets" / "jarvis.ico"
NET_HOST = "api.anthropic.com"     # Jarvis's brain; reachable = the network is up
POLL_S = 2.0
SIGN_IN_S = 300.0                  # just_signed_in: Windows' desktop is younger than this

TASK = "Jarvis at sign-in"

DEFAULTS = {
    # 2026-11-24 (owner: "it takes a lot of time to load when pc boots"): no fixed wait;
    # the mic and network checks below are what matters (was 10 s, plus Windows' own
    # ~40 s before Startup-folder apps run, now a Task Scheduler task at sign-in).
    "startup_delay_s": 0.0,
    "startup_mic_wait_s": 90.0,   # then wait up to this long for his mic
    "startup_net_wait_s": 45.0,   # and for the network
}

# FOLDERID_Startup {B97D20BB-F46A-4C97-BA10-5E3608430854}
_STARTUP_ID = (0xB97D20BB, 0xF46A, 0x4C97, (0xBA, 0x10, 0x5E, 0x36, 0x08, 0x43, 0x08, 0x54))


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def startup_folder() -> Path:
    """His Startup folder (shell:startup), from Windows, not guessed."""
    a, b, c, d = _STARTUP_ID
    gid = _GUID(a, b, c, (ctypes.c_ubyte * 8)(*d))
    out = ctypes.c_wchar_p()
    shell32 = ctypes.windll.shell32
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), wintypes.DWORD,
                                             wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    if shell32.SHGetKnownFolderPath(ctypes.byref(gid), 0, None, ctypes.byref(out)) != 0:
        raise OSError("couldn't find the Startup folder")
    try:
        return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def shortcut_path() -> Path:
    return startup_folder() / NAME


def _in_package() -> str | None:
    """The app package this process runs in (the Claude app), or None."""
    from .app import _app_package
    return _app_package()


def pythonw() -> Path:
    return ROOT / ".venv" / "Scripts" / "pythonw.exe"


_PS = r"""
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:JV_LNK)
$s.TargetPath = $env:JV_TARGET
$s.Arguments = $env:JV_ARGS
$s.WorkingDirectory = $env:JV_DIR
if ($env:JV_ICON) { $s.IconLocation = $env:JV_ICON }
$s.Description = $env:JV_DESC
$s.Save()
"""


def _make_shortcut(lnk: Path, target: Path, args: str, workdir: Path, icon: Path | None,
                   description: str = "Jarvis voice assistant (starts at sign-in)") -> None:
    env = dict(os.environ, JV_LNK=str(lnk), JV_TARGET=str(target), JV_ARGS=args,
               JV_DIR=str(workdir), JV_ICON=str(icon) if icon else "", JV_DESC=description)
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS],
                   env=env, check=True, capture_output=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def install() -> str:
    pkg = _in_package()
    if pkg:
        return (f"Not done: this runs inside the app package {pkg}, so Windows would never "
                "see the shortcut. Run it from a normal window.")
    if not pythonw().exists():
        return f"Not done: {pythonw()} is missing."
    lnk = shortcut_path()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    _make_shortcut(lnk, pythonw(), ARGS, ROOT, ICON if ICON.exists() else None)
    return f"Jarvis will start when you sign in ({lnk})."


def remove() -> str:
    pkg = _in_package()
    if pkg:
        return f"Not done: this runs inside the app package {pkg}."
    lnk = shortcut_path()
    if not lnk.exists():
        return "Jarvis wasn't set to start at sign-in."
    lnk.unlink()
    return "Jarvis won't start at sign-in any more."


def status() -> str:
    lnk = shortcut_path()
    short = f"shortcut on ({lnk})" if lnk.exists() else "shortcut off"
    return f"{short}; task {task_status()}"


# ---- the Task Scheduler task (2026-11-24) ---------------------------------------------
# Windows runs Startup-folder apps ~40 s after sign-in (12:55:23 sign-in, Jarvis launched
# 12:56:03 that day); a task with an "at log on" trigger starts at once. Normal priority
# (a task's default 7 is below normal), no time limit (the default 72 h would end
# Jarvis), on battery too, never a second copy. The shortcut stays as a fallback: a
# second start finds Jarvis running and leaves (the mutex).

_TASK_PS = r"""
$ErrorActionPreference = 'Stop'
$me = "$env:USERDOMAIN\$env:USERNAME"
$a = New-ScheduledTaskAction -Execute $env:JV_TARGET -Argument $env:JV_ARGS -WorkingDirectory $env:JV_DIR
$t = New-ScheduledTaskTrigger -AtLogOn -User $me
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 4 -StartWhenAvailable
$p = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $env:JV_TASK -Action $a -Trigger $t -Settings $s -Principal $p -Description 'Starts Jarvis (voice assistant) as soon as you sign in.' -Force | Out-Null
'ok'
"""


def _ps(script: str, **env) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                          env=dict(os.environ, **env), capture_output=True, text=True,
                          timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def install_task() -> str:
    if not pythonw().exists():
        return f"Not done: {pythonw()} is missing."
    r = _ps(_TASK_PS, JV_TARGET=str(pythonw()), JV_ARGS=ARGS, JV_DIR=str(ROOT), JV_TASK=TASK)
    if r.returncode != 0 or "ok" not in r.stdout:
        return f"Not done: {(r.stderr or r.stdout).strip()[:300]}"
    return f"Jarvis starts as soon as you sign in (task {TASK!r})."


def remove_task() -> str:
    r = _ps("Unregister-ScheduledTask -TaskName $env:JV_TASK -Confirm:$false", JV_TASK=TASK)
    return "Task removed." if r.returncode == 0 else "There was no task."


def task_status() -> str:
    r = _ps("(Get-ScheduledTask -TaskName $env:JV_TASK -ErrorAction Stop).State", JV_TASK=TASK)
    return r.stdout.strip().lower() if r.returncode == 0 and r.stdout.strip() else "off"


# ---- the wait at sign-in -------------------------------------------------------------

def mic_ready(name_part: str) -> bool:
    """Is his mic in Windows' device list yet? Re-reads the list (PortAudio caches it);
    safe here because no stream is open before Jarvis starts."""
    import sounddevice as sd

    from .micwatch import any_mic
    try:
        try:
            sd._terminate()
        except Exception:                # not running: an earlier start of it failed
            log.debug("couldn't close PortAudio first", exc_info=True)
        sd._initialize()
        wasapi = next((i for i, api in enumerate(sd.query_hostapis())
                       if api["name"] == "Windows WASAPI"), None)
        for d in sd.query_devices():
            if d["max_input_channels"] > 0 and d["hostapi"] == wasapi and (
                    any_mic(name_part) or name_part.lower() in d["name"].lower()):
                return True
    except Exception:
        log.debug("mic check at sign-in failed", exc_info=True)
    return False


def net_ready(host: str = NET_HOST) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def just_signed_in() -> bool:
    """Did Windows' desktop start in the last few minutes? Then the mic and the network may still
    be coming up. Not for the Start button, which starts Jarvis the same way hours later (25 Dec
    2026: with no mic a person looked at an empty screen for 90 s). Unclear = yes."""
    try:
        import psutil
        pid = ctypes.c_ulong()
        user32 = ctypes.windll.user32
        user32.GetWindowThreadProcessId(ctypes.c_void_p(user32.GetShellWindow()), ctypes.byref(pid))
        return time.time() - psutil.Process(pid.value).create_time() < SIGN_IN_S if pid.value else True
    except Exception:
        log.debug("couldn't tell when he signed in", exc_info=True)
        return True


def wait_for_sign_in(cfg: dict, *, mic=None, net=None, running=None, signed_in=None,
                     sleep=time.sleep, clock=time.monotonic) -> tuple[bool, dict]:
    """Wait before a sign-in start. (go, facts): go is False when another Jarvis came up
    meanwhile (then this one leaves without a word). Waiting too long for the mic or the
    network still starts Jarvis: the listener falls back / Claude's backup takes over,
    as on any start. signed_in: just_signed_in, or None to wait whatever it says."""
    g = {**DEFAULTS, **(cfg.get("general") or {})}
    name = (cfg.get("audio") or {}).get("device", "")
    mic = mic or (lambda: mic_ready(name))
    net = net or net_ready
    running = running or (lambda: False)
    t0 = clock()
    facts = {"delay_s": float(g["startup_delay_s"])}
    end = t0 + facts["delay_s"]
    while clock() < end:
        if running():
            return False, facts
        sleep(min(POLL_S, max(0.0, end - clock())))
    mic_by = clock() + float(g["startup_mic_wait_s"])
    net_by = clock() + float(g["startup_net_wait_s"])
    have_mic = have_net = False
    while True:
        if running():
            return False, facts
        have_mic = have_mic or mic()
        have_net = have_net or net()
        now = clock()
        if (have_mic or now >= mic_by) and (have_net or now >= net_by):
            break
        if signed_in is not None and not signed_in():
            break                        # nothing is still coming up: say what is wrong now
        signed_in = None                 # asked once
        sleep(POLL_S)
    facts.update(mic=have_mic, net=have_net, waited_s=round(clock() - t0, 1))
    if running():
        return False, facts
    return True, facts


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="jarvis.autostart")
    ap.add_argument("what", choices=["on", "off", "status", "task-on", "task-off"])
    ap.add_argument("--report", help="also write the result to this file")
    a = ap.parse_args(argv)
    try:
        out = {"on": install, "off": remove, "status": status, "task-on": install_task,
               "task-off": remove_task}[a.what]()
        if a.what != "status":
            out += f" [now {status()}]"
    except Exception as e:
        out = f"failed: {e!r}"
    out += f" [package: {_in_package() or 'none'}]"
    print(out)
    if a.report:
        Path(a.report).write_text(out + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
