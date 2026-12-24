"""Is one of the chosen apps already installed on this PC some other way? (check 2026-12-04)

A normal install shares the sign-in session with any other copy of the same app: the same mutex and stop event
(Local\\JarvisStop is per session), the same ports and the same key names. On a PC where Jarvis or the agents already
run on their own, a normal Suite install would stop that copy from the Nova window and could save keys over its own.
So before a normal install changes anything, it refuses with one plain line when a chosen part:
- already runs (its mutex is held, or its port answers) and this install did not set it up;
- has a sign-in task this install did not make (its own Suite name, or the task its stand-alone install makes);
- has a task Windows cannot answer for (fail closed).
A trial never needs this: it touches none of those.
"""
from __future__ import annotations

from . import tasks

# The sign-in task each app makes when it is installed on its own, outside Nova (jarvis/autostart.py TASK).
STANDALONE_TASKS = {"jarvis": ("Jarvis at sign-in",)}

TRIAL_FILE = "Install-Nova-Trial.cmd"


def _hint(ctx) -> str:
    """What to do next. The trial launcher is named only when this copy has it (a friend's pack does not)."""
    if (ctx.layout.suite_dir / TRIAL_FILE).is_file():
        return f"To try Nova on this PC without touching that copy, use {TRIAL_FILE}."
    return "Remove that other copy first, or go back and leave this app unticked."


def our_task(ctx, name, root) -> bool:
    """Task Scheduler has a task by this name that works in this install folder: made by this install."""
    try:
        return tasks.made_for(ctx.world.task_xml(name), root)
    except NotImplementedError:
        return False


def _runs_now(ctx, part) -> bool:
    kind, value = part.running["kind"], part.running["value"]
    if kind == "mutex":
        return bool(ctx.world.mutex_exists(value))
    if kind == "port":
        return bool(ctx.world.port_open(int(str(value).split("/")[0])))
    return False          # a plain program name may be anyone's: not a sign of another install


def other_install(ctx, ids, state=None) -> str | None:
    """None when a normal install of these parts is safe here, else one plain line saying why not. state: the install
    folder's install.json when ctx is the unzipped pack (preflight --into)."""
    state = state or ctx.state
    data = state.read()
    if data.get("trial") is True:
        return None
    own = set(data.get("selected") or [])
    recorded = data["parts"]
    root = state.path.parent.parent          # the install folder
    for part in ctx.parts:
        if part.id not in ids or part.id in own or not part.runs_on(ctx.world.platform()):
            continue
        # "selected" is written at the end of an install. One that was cut short (the PC shut down) already made this
        # app's sign-in task, and the app runs from it after the next sign-in: still this install, not another one.
        entry = recorded.get(part.id)
        name = tasks.task_name(part.id, part.task_name)
        if (isinstance(entry, dict) and entry.get("task")) or (part.at_sign_in and our_task(ctx, name, root)):
            continue
        if _runs_now(ctx, part):
            return (f"{part.title} is already running on this PC from another install, so Nova stopped "
                    f"here and changed nothing. {_hint(ctx)}")
        names = list(STANDALONE_TASKS.get(part.id, ()))
        if part.at_sign_in:
            names.append(name)
        for name in names:
            there = ctx.world.task_exists(name)
            if there is None:
                return (f"Windows could not say whether this app already starts at sign-in ('{name}'), so Nova "
                        "stopped here and changed nothing. Restart the PC and try again.")
            if there:
                return (f"{part.title} is already installed on this PC (its start at sign-in '{name}' exists and Nova "
                        f"did not make it), so Nova stopped here and changed nothing. {_hint(ctx)}")
    return None
