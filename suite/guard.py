"""Is one of the chosen apps already installed on this PC some other way? (check 2026-12-04)

A normal install shares the sign-in session with any other copy of the same app: the same mutex and stop event
(Local\\JarvisStop is per session), the same ports and the same key names. On a PC where Jarvis or the agents already
run on their own, a normal Suite install would stop that copy from the Suite window and could save keys over its own.
So before a normal install changes anything, it refuses with one plain line when a chosen part:
- already runs (its mutex is held, or its port answers) and this install did not set it up;
- has a sign-in task this install did not make (its own Suite name, or the task its stand-alone install makes);
- has a task Windows cannot answer for (fail closed).
A trial never needs this: it touches none of those.
"""
from __future__ import annotations

from . import tasks

# The sign-in task each app makes when it is installed on its own, outside the Suite (jarvis/autostart.py TASK).
STANDALONE_TASKS = {"jarvis": ("Jarvis at sign-in",)}

TRIAL_HINT = "To try the Suite on this PC without touching that copy, use Install-Suite-Trial.cmd."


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
    for part in ctx.parts:
        if part.id not in ids or part.id in own or not part.runs_on(ctx.world.platform()):
            continue
        if _runs_now(ctx, part):
            return (f"{part.title} is already running on this PC from another install, so the Suite stopped "
                    f"here and changed nothing. {TRIAL_HINT}")
        names = list(STANDALONE_TASKS.get(part.id, ()))
        entry = recorded.get(part.id)
        if part.at_sign_in and not (isinstance(entry, dict) and entry.get("task")):
            names.append(tasks.task_name(part.id, part.task_name))
        for name in names:
            there = ctx.world.task_exists(name)
            if there is None:
                return (f"Windows could not say whether the sign-in task '{name}' exists, so the Suite stopped here "
                        f"and changed nothing. Run it from a normal (not elevated) window. {TRIAL_HINT}")
            if there:
                return (f"{part.title} is already installed on this PC (a sign-in task called '{name}' exists and "
                        f"this Suite did not make it), so the Suite stopped here and changed nothing. {TRIAL_HINT}")
    return None
