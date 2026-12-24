"""Task Scheduler tasks as data. Only the World registers them, and only on Windows."""
from __future__ import annotations

import ntpath
import re
import subprocess
from xml.sax.saxutils import escape, unescape

TASK_PREFIX = "Suite - "
CHECK_TASK = "Suite check"
# A trial install (apply --trial, 2026-12-04) uses its own names, never a part's custom task_name: on a PC that already
# runs the same apps ("Sub-Agent 01 - ..." tasks of the owner's own), a trial must not overwrite or later delete them.
TRIAL_PREFIX = "Suite Trial - "
TRIAL_CHECK_TASK = "Suite Trial - check"


def task_name(part_id: str, custom: str = "", trial: bool = False) -> str:
    """The part's own task_name when its suite.json has one (the agents', which the Orchestrator looks for)."""
    if trial:
        return TRIAL_PREFIX + part_id
    return custom or TASK_PREFIX + part_id


def check_task(trial: bool = False) -> str:
    return TRIAL_CHECK_TASK if trial else CHECK_TASK


def made_for(xml: str, root) -> bool:
    """True when this task's own definition works in this install folder: this install made it, also when install.json
    does not say so (a PC shut down between the two, or a folder deleted by hand and installed again)."""
    found = re.search(r"<WorkingDirectory>(.*?)</WorkingDirectory>", xml or "", re.S)
    if not found:
        return False

    def norm(path):
        return ntpath.normcase(ntpath.normpath(str(path).strip().strip('"'))).rstrip("\\")
    there, here = norm(unescape(found.group(1))), norm(root)
    return bool(here) and (there == here or there.startswith(here + "\\"))


def command_line(argv) -> tuple[str, str]:
    """(program, arguments as one string) the way Windows wants them."""
    return argv[0], subprocess.list2cmdline(list(argv[1:]))


def _xml(trigger: str, user: str, argv, cwd: str, description: str, priority: int | None = None,
         enabled: bool = True) -> str:
    program, args = command_line(argv)
    arguments = f"<Arguments>{escape(args)}</Arguments>" if args else ""
    level = f"<Priority>{int(priority)}</Priority>" if priority is not None else ""
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        f"  <RegistrationInfo><Description>{escape(description)}</Description></RegistrationInfo>\n"
        f"  <Triggers>{trigger}</Triggers>\n"
        "  <Principals><Principal id=\"Author\">"
        f"<UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>"
        "</Principal></Principals>\n"
        "  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>"
        "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>"
        "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable>"
        f"<ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Enabled>{'true' if enabled else 'false'}</Enabled>{level}</Settings>\n"
        "  <Actions Context=\"Author\"><Exec>"
        f"<Command>{escape(program)}</Command>{arguments}<WorkingDirectory>{escape(cwd)}</WorkingDirectory>"
        "</Exec></Actions>\n"
        "</Task>\n")


def sign_in_xml(user: str, argv, cwd: str, description: str, enabled: bool = True) -> str:
    """Starts the program when this user signs in to Windows, at normal priority: a task's own default (7) is below
    normal, and a part started below normal (Jarvis's always-on microphone and wake word) drops sound or wakes late
    on a busy PC. Jarvis's own sign-in task uses 4 for the same reason."""
    return _xml(f"<LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger>",
                user, argv, cwd, description, priority=4, enabled=enabled)


def hourly_xml(user: str, argv, cwd: str, description: str, start: str = "2026-01-01T00:00:00",
               enabled: bool = True) -> str:
    """Starts the program once an hour, and two minutes after this user signs in (the network is up by then), so the
    access check does not wait up to an hour after a sign-in."""
    trigger = (f"<TimeTrigger><StartBoundary>{escape(start)}</StartBoundary><Enabled>true</Enabled>"
               "<Repetition><Interval>PT1H</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>"
               "</TimeTrigger>"
               f"<LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId><Delay>PT2M</Delay>"
               "</LogonTrigger>")
    return _xml(trigger, user, argv, cwd, description, enabled=enabled)
