"""Register the nightly review (scripts/nightly_review.py) with Windows Task Scheduler:
task "Jarvis nightly review", every day at 04:30, below-normal priority, for this user
only (no admin), with the project's venv pythonw (no console window). A missed run (the
PC was off or asleep) runs when the PC is next available.

    .venv\\Scripts\\python scripts\\install_nightly.py            # install (or update)
    .venv\\Scripts\\python scripts\\install_nightly.py --remove
    .venv\\Scripts\\python scripts\\install_nightly.py --status
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK = "Jarvis nightly review"
AT = "04:30"
SCRIPT = ROOT / "scripts" / "nightly_review.py"

_TASK_PS = r"""
$ErrorActionPreference = 'Stop'
$me = "$env:USERDOMAIN\$env:USERNAME"
$a = New-ScheduledTaskAction -Execute $env:JV_TARGET -Argument $env:JV_ARGS -WorkingDirectory $env:JV_DIR
$t = New-ScheduledTaskTrigger -Daily -At $env:JV_AT
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew -Priority 7
$p = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $env:JV_TASK -Action $a -Trigger $t -Settings $s -Principal $p -Description 'Jarvis: reviews the day''s failed commands and saves data-only fixes (scripts/nightly_review.py).' -Force | Out-Null
'ok'
"""


def pythonw() -> Path:
    return ROOT / ".venv" / "Scripts" / "pythonw.exe"


def _ps(script: str, **env) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                          env=dict(os.environ, **env), capture_output=True, text=True,
                          timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def install() -> str:
    if not pythonw().exists():
        return f"Not done: {pythonw()} is missing."
    if not SCRIPT.exists():
        return f"Not done: {SCRIPT} is missing."
    r = _ps(_TASK_PS, JV_TARGET=str(pythonw()), JV_ARGS=f'"{SCRIPT}"', JV_DIR=str(ROOT),
            JV_TASK=TASK, JV_AT=AT)
    if r.returncode != 0 or "ok" not in r.stdout:
        return f"Not done: {(r.stderr or r.stdout).strip()[:300]}"
    return f"Installed: {TASK!r} runs every day at {AT} (below-normal priority)."


def remove() -> str:
    r = _ps("Unregister-ScheduledTask -TaskName $env:JV_TASK -Confirm:$false", JV_TASK=TASK)
    return "Task removed." if r.returncode == 0 else "There was no task."


def status() -> str:
    r = _ps("$t = Get-ScheduledTask -TaskName $env:JV_TASK -ErrorAction Stop; "
            "$i = $t | Get-ScheduledTaskInfo; "
            "\"$($t.State); last run $($i.LastRunTime) (result $($i.LastTaskResult)); "
            "next run $($i.NextRunTime)\"", JV_TASK=TASK)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "not installed"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Install the Jarvis nightly review task.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--remove", action="store_true")
    g.add_argument("--status", action="store_true")
    a = ap.parse_args(argv)
    print(remove() if a.remove else status() if a.status else install())
    return 0


if __name__ == "__main__":
    sys.exit(main())
