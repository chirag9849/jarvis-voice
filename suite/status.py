"""What the window shows: is each part running, can it start or stop, and what is missing (the setup checks)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import tasks
from .context import Ctx
from .plan import apply_plan, build_plan, resolve_argv, setup_id, venv_looks_made
from .world import NetworkError


def is_running(ctx: Ctx, part) -> bool:
    kind, value = part.running["kind"], part.running["value"]
    w = ctx.world
    if kind == "mutex":
        return w.mutex_exists(value)
    if kind == "port":
        return w.port_open(int(str(value).split("/")[0]))
    return w.process_running(value)


def _wait(ctx: Ctx, part, want: bool, seconds: float) -> bool:
    """Look every half second until the part is (or is not) running, at most this long."""
    waited = 0.0
    while True:
        if is_running(ctx, part) == want:
            return True
        if waited >= seconds:
            return False
        ctx.world.sleep(0.5)
        waited += 0.5


def missing_keys(ctx: Ctx, part) -> list:
    return [k["env"] for k in part.keys if k["need"] == "required" and not ctx.world.get_user_env(k["env"])]


def start_part(ctx: Ctx, part, wait_s: float = 8) -> tuple[bool, str]:
    """(ok, plain words). Refuses when access is switched off, the part is not set up, or a required key is missing."""
    blocked = ctx.access.block_message()
    if blocked:
        return False, blocked
    if not part.runs_on(ctx.platform):
        return False, f"{part.title} does not run on this PC ({ctx.platform})."
    if is_running(ctx, part):
        return True, f"{part.title} is already running."
    need = missing_keys(ctx, part)
    if need:
        return False, f"{part.title} needs {', '.join(need)} first. Use Fix in the setup list."
    argv = resolve_argv(part, part.start, ctx.layout, ctx.platform)
    exe = Path(argv[0])
    if exe.is_absolute() and str(ctx.layout.venvs) in str(exe) and not exe.exists():
        return False, f"{part.title} is not set up yet (its Python environment is missing). Use Fix in the setup list."
    try:
        ctx.world.spawn(argv, cwd=str(part.folder))
    except OSError as err:
        return False, f"{part.title} could not be started: {err.strerror or err}"
    if _wait(ctx, part, True, wait_s):
        return True, f"{part.title} is running."
    return False, f"{part.title} was started but does not show as running yet. Check again in a moment."


def stop_part(ctx: Ctx, part, wait_s: float = 8) -> tuple[bool, str]:
    if not is_running(ctx, part):
        return True, f"{part.title} is not running."
    stop = part.stop
    if not stop:
        return False, f"{part.title} has no way to be stopped from here."
    ok = _send_stop(ctx, part, stop)
    fallback = part.stop_fallback
    if not ok and fallback:
        ok = _send_stop(ctx, part, fallback)       # the normal stop was not there (an older version of the part)
    if not ok:
        return False, f"{part.title} did not accept the stop request."
    if _wait(ctx, part, False, wait_s):
        return True, f"{part.title} is stopped."
    if fallback and stop is not fallback:
        _send_stop(ctx, part, fallback)            # it heard the stop and kept running
        if _wait(ctx, part, False, wait_s):
            return True, f"{part.title} is stopped."
    return False, f"{part.title} was asked to stop but is still running."


def _send_stop(ctx: Ctx, part, stop: dict) -> bool:
    kind, value = stop["kind"], stop["value"]
    if kind == "event":
        return ctx.world.event_signal(value)
    if kind == "port":
        port, _, path = str(value).partition("/")
        try:
            ctx.world.http("POST", f"http://127.0.0.1:{int(port)}/{path or 'stop'}", b"", {}, timeout=5)
        except NetworkError:
            return False
        return True
    return ctx.world.run(resolve_argv(part, value, ctx.layout, ctx.platform), cwd=str(part.folder), timeout=60).code == 0


def stop_all(ctx: Ctx, say=print) -> list:
    """Switch every running part off (the check calls this when access is cancelled or has lapsed). Returns the ids
    of the parts that were running, so the check can start them again once access reads fine."""
    stopped = []
    for part in ctx.selected():
        if is_running(ctx, part):
            stopped.append(part.id)
            say(stop_part(ctx, part)[1])
    return stopped


def start_sign_in_parts(ctx: Ctx, say=print, also=()) -> None:
    """Start the installed parts that start at sign-in and are not running (the check calls this when access is
    confirmed again after a lapse), and the parts named in also (the ones an earlier check switched off)."""
    also = set(also or ())
    for part in ctx.selected():
        if (part.at_sign_in or part.id in also) and part.runs_on(ctx.platform) and not is_running(ctx, part):
            say(start_part(ctx, part)[1])


# ---------------------------------------------------------------- the setup checks

def _row(id_, part, label, status, note="", fix=False):
    return {"id": id_, "part": part, "label": label, "status": status, "note": note, "fix": fix}


def _requirements_hash(part) -> str:
    try:
        return hashlib.sha256((part.folder / part.requirements).read_bytes()).hexdigest()
    except OSError:
        return ""


def checks(ctx: Ctx, quick: bool = False) -> list:
    """The setup list: OK, NOT YET (with a Fix) or OPTIONAL. Reads state; changes nothing. quick trusts install.json
    for the tasks instead of asking Task Scheduler (one schtasks run per task): the window's timer uses it."""
    rows = []
    selected = ctx.selected()
    have = ctx.world.python_version()
    want = max((tuple(int(x) for x in p.python.split(".")) for p in selected), default=(3, 12))
    if tuple(have[:2]) >= want:
        rows.append(_row("python", "", "Python", "OK", f"Python {have[0]}.{have[1]}"))
    else:
        rows.append(_row("python", "", "Python", "NOT YET",
                         f"Python {want[0]}.{want[1]} or newer is needed; this PC has {have[0]}.{have[1]}."))
    if ctx.mode == "friend":
        state = ctx.access.status()
        if state == "ok":
            rows.append(_row("activation", "", "Activation", "OK", "Activated on this PC"))
        else:
            rows.append(_row("activation", "", "Activation", "NOT YET", ctx.access.message_for(state), fix=True))
        if ctx.platform == "windows":
            ok = bool(ctx.state.read().get("check_task")) and (quick or ctx.world.task_exists(tasks.CHECK_TASK))
            rows.append(_row("task:check", "", "Hourly access check", "OK" if ok else "NOT YET",
                             "" if ok else "The task that checks access once an hour is not set up.", fix=not ok))
    for p in selected:
        entry = ctx.state.part(p.id)
        venv_ok = venv_looks_made(ctx.layout, p.id, ctx.platform)
        rows.append(_row(f"venv:{p.id}", p.id, f"{p.title}: Python environment", "OK" if venv_ok else "NOT YET",
                         "" if venv_ok else "Not made yet.", fix=not venv_ok))
        if p.requirements:
            ok = venv_ok and entry.get("deps") == _requirements_hash(p) and bool(entry.get("deps"))
            rows.append(_row(f"deps:{p.id}", p.id, f"{p.title}: packages", "OK" if ok else "NOT YET",
                             "" if ok else "Not installed, or the list changed.", fix=not ok))
        if p.setup:
            done = entry.get("setup_done") if isinstance(entry.get("setup_done"), list) else []
            ok = all(setup_id(p.id, argv) in done for argv in p.setup)
            rows.append(_row(f"setup:{p.id}", p.id, f"{p.title}: setup steps", "OK" if ok else "NOT YET",
                             "" if ok else "Not finished.", fix=not ok))
        for k in p.keys:
            saved = bool(ctx.world.get_user_env(k["env"]))
            label = f"{p.title}: {k['env']}"
            if saved:
                rows.append(_row(f"key:{k['env']}", p.id, label, "OK", "Saved"))
            elif k["need"] == "required":
                rows.append(_row(f"key:{k['env']}", p.id, label, "NOT YET", k["why"], fix=True))
            else:
                rows.append(_row(f"key:{k['env']}", p.id, label, "OPTIONAL", k["why"], fix=True))
        if p.at_sign_in and ctx.platform == "windows":
            ok = bool(entry.get("task")) and (quick or ctx.world.task_exists(tasks.task_name(p.id, p.task_name)))
            rows.append(_row(f"task:{p.id}", p.id, f"{p.title}: starts at sign-in", "OK" if ok else "NOT YET",
                             "" if ok else "The sign-in task is not set up.", fix=not ok))
    return rows


def statuses(ctx: Ctx, quick: bool = False) -> dict:
    """The window's data in one piece, the setup checks included (one Python start for the window, not two)."""
    access = ctx.access.status()
    blocked = None if access in ("off", "ok") else ctx.access.message_for(access)
    rows = []
    found = checks(ctx, quick)
    todo = {c["part"] for c in found if c["status"] == "NOT YET" and c["part"]}
    for p in ctx.selected():
        if not p.runs_on(ctx.platform):
            continue
        running = is_running(ctx, p)
        if blocked and access == "busy":
            word, note = ("running" if running else "stopped"), "Access could not be read just now."
        elif blocked:
            word, note = "off", "Switched off until access is confirmed."
        elif running:
            word, note = "running", ""
        elif p.id in todo:
            word, note = "needs attention", "See the setup list."
        else:
            word, note = "stopped", ""
        entry = ctx.state.part(p.id)
        rows.append({"id": p.id, "title": p.title, "about": p.about, "status": word, "note": note,
                     "version": entry.get("release") or p.version, "can_stop": bool(p.stop) and running,
                     "can_start": not running and not blocked, "source": bool(p.source)})
    from . import addagent, site
    agents = addagent.agents_dir(ctx.layout)
    return {"mode": ctx.mode, "access": access, "message": blocked or "", "platform": ctx.platform,
            "parts": rows, "checks": found, "problems": [{"folder": str(f), "why": w} for f, w in ctx.problems],
            # the window offers "Add an agent" and "My agent website" only when this install has the agents
            "can_add_agent": (agents / "_template" / "suite.json").is_file(),
            "can_make_site": (ctx.layout.root.joinpath(*site.SITE_DIR) / site.TOOL).is_file()}


# ---------------------------------------------------------------- Fix

def fix(ctx: Ctx, check_id: str, ask, ask_secret, say=print) -> bool:
    """Do what a failed check needs. ask(prompt) and ask_secret(prompt) read a typed line (None when nobody can
    answer). True when it was done."""
    from . import friend, keys
    kind, _, rest = check_id.partition(":")
    if kind == "activation":
        return friend.interactive_activate(ctx.access, ask, say) == 0
    if kind == "key":
        value = ask_secret(f"Type or paste {rest} (it is not shown), then press Enter:")
        try:
            keys.save_key(ctx.world, ctx.parts, rest, value or "")
        except keys.KeyProblem as err:
            say(str(err))
            return False
        say(f"{rest} is saved.")
        return True
    sel = [p.id for p in ctx.selected()]
    plan = build_plan(ctx.parts, ctx.layout, ctx.platform, sel, friend=ctx.mode == "friend",
                      user=ctx.world.account(), python_exe=ctx.world.python_exe())
    if kind == "task":
        plan.steps = [s for s in plan.steps if s.id == check_id]
    elif kind in ("venv", "deps", "setup"):
        plan.steps = [s for s in plan.steps if s.part == rest.split(":")[0]]
    else:
        say(f"Nothing to fix for {check_id}.")
        return False
    if not plan.steps:
        say(f"Nothing to fix for {check_id}.")
        return False
    results = apply_plan(ctx.world, plan, ctx.layout, ctx.parts, say)
    return all(v == "ok" for v in results.values())


# ---------------------------------------------------------------- Remove

def _drop_task(ctx: Ctx, pid: str, entry) -> str | None:
    """Delete the sign-in task install.json records for one part (by the name it was registered under) and forget it.
    Returns the task's name when Windows would not let it go (it stays recorded, so a later run finds it)."""
    if not isinstance(entry, dict) or not entry.get("task"):
        return None                                     # this install made no sign-in task for it
    part = next((p for p in ctx.parts if p.id == pid), None)
    name = entry.get("task_name") if isinstance(entry.get("task_name"), str) and entry.get("task_name") else \
        tasks.task_name(pid, part.task_name if part else "")
    if ctx.world.task_exists(name) and not ctx.world.task_remove(name):
        return name
    ctx.state.set_part(pid, task=False)
    return None


def drop_left_out(ctx: Ctx, keep, say=print) -> list:
    """After an install with fewer apps ticked than before: an app no longer ticked is stopped and its sign-in task
    deleted, or it would keep starting at every sign-in while the window no longer shows it. Returns the task names
    Windows would not let go of."""
    keep, left = set(keep), []
    for pid, entry in sorted(ctx.state.read()["parts"].items()):
        if pid in keep or not isinstance(entry, dict) or not entry.get("task"):
            continue
        part = next((p for p in ctx.parts if p.id == pid), None)
        if part is not None and is_running(ctx, part):
            say(stop_part(ctx, part)[1])
        name = _drop_task(ctx, pid, entry)
        title = part.title if part is not None else pid
        if name:
            left.append(name)
            say(f"{title} is no longer ticked, but Windows did not let its sign-in task ({name}) be removed. Run "
                "'python -m suite remove' as administrator, or delete the task in Task Scheduler.")
        else:
            say(f"{title} is no longer ticked, so it no longer starts when you sign in.")
    return left


def remove(ctx: Ctx, say=print) -> int:
    """Undo what this install registered: stop the parts, and delete the sign-in tasks and the hourly check that
    install.json says it made (never a task by the same name that something else made). A task Windows will not let
    go of stays recorded, so running this again as administrator finds it. Files, data and saved keys stay (a key may
    be used by other programs too); the words say how to remove those. 0 when every task is gone."""
    from . import keys
    left, still = [], []
    for part in ctx.selected():
        if is_running(ctx, part):
            ok, words = stop_part(ctx, part)
            say(words)
            if not ok:
                still.append(part.title)
    # every task install.json records, also for a part a later install left out or whose folder is gone
    for pid, entry in sorted(ctx.state.read()["parts"].items()):
        name = _drop_task(ctx, pid, entry)
        if name:
            left.append(name)
    if ctx.state.read().get("check_task"):
        if ctx.world.task_exists(tasks.CHECK_TASK) and not ctx.world.task_remove(tasks.CHECK_TASK):
            left.append(tasks.CHECK_TASK)
        else:
            ctx.state.set_flag("check_task", False)
    if left:
        say("Windows did not let these tasks be removed: " + ", ".join(left) + ". Open PowerShell with 'Run as "
            f"administrator', go to {ctx.layout.root} and run the same command again.")
        return 1
    ctx.state.set_flag("selected", [])
    say("The Suite's sign-in tasks are removed" + (", and its apps are stopped." if not still else
        ". These apps did not stop: " + ", ".join(still) + ". Close them, or sign out of Windows."))
    say(f"To finish, delete the folder {ctx.layout.root} and the Suite shortcuts on your desktop and in the Start "
        "menu. That also deletes the apps' own data, such as Jarvis's memory and logs.")
    saved = [r["env"] for r in keys.key_rows(ctx.parts, ctx.world) if r["saved"]]
    if saved:
        say("Your keys are kept as user settings, because other programs may use them: " + ", ".join(saved) + ". "
            "To remove one, run this in PowerShell with its name: "
            "[Environment]::SetEnvironmentVariable(\"NAME\", $null, \"User\")")
    return 0


def as_json(data) -> str:
    # plain ASCII: on Windows a pipe to PowerShell is in the ANSI code page (and -E keeps PYTHONIOENCODING out), so a
    # title outside it would crash the print or arrive garbled. ConvertFrom-Json turns the \u escapes back.
    return json.dumps(data, ensure_ascii=True)
