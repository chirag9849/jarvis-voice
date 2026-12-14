"""The friend-first window's commands (2026-12-10): what to ask before an install, saving keys and details, the
install with progress, the dashboard, the To do list, icons and shortcuts, the Windows Settings entry, and removing
one app or the whole of Nova.

The window (SuiteApp.ps1) only draws. Every answer here is plain data for JSON. Every change goes through the World.
No key value is ever printed, logged or returned: only the names of keys and whether they are saved.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path, PureWindowsPath

from . import friend, guard, icons, keys, status, tasks, updates
from .plan import apply_plan, build_plan, option_on, option_steps, resolve_argv, select, set_option
from .world import has_nvidia, safe_cleanup_folder

UNINSTALL_KEY = "Suite"               # the registry key under Uninstall: an ID, kept so an older install is found again
UNINSTALL_NAME = "Nova"               # what Windows Settings, Apps shows
APPS_FOLDER = "Nova apps"             # Start menu folder for the apps' own shortcuts (2026-12-13: was "Suite apps")
OLD_APPS_FOLDER = "Suite apps"        # the old folder name: its shortcuts are still ours to move or delete
SAVED = "saved_env"                   # install.json: {env: {"had_before": bool}} for every key or detail Nova saved
TODO_DONE = "todo_done"               # install.json parts[<id>]: the To do items finished
MAX_INPUT = 400


class Refused(Exception):
    """A request that cannot be done, in plain words. Nothing was changed."""


# ---------------------------------------------------------------- before an install

def _titles(ctx, ids) -> list:
    by_id = {p.id: p.title for p in ctx.parts}
    return [by_id.get(i, i) for i in ids]


def part_rows(ctx, icon_dir=None) -> list:
    """Page 1's cards: every part, whether it is installed, runs here, and its picture (written to icon_dir)."""
    made = icons.write_icons(ctx.parts, icon_dir) if icon_dir else {}
    installed = set(ctx.state.read().get("selected") or [])
    rows = []
    opts = {r["part"]: [] for r in option_rows(ctx, ctx.parts)}
    for r in option_rows(ctx, ctx.parts):
        opts[r["part"]].append(r)
    for p in ctx.parts:
        rows.append({"options": opts.get(p.id, []), "id": p.id, "title": p.title, "about": p.about, "default_on": p.default_on, "needs": p.needs,
                     "needs_titles": _titles(ctx, p.needs), "platforms": p.platforms,
                     "runs_here": p.runs_on(ctx.platform), "installed": p.id in installed,
                     "icon": made.get(p.id, {}).get("png", ""), "page": p.page,
                     "keys": [{"env": k["env"], "need": k["need"], "why": k["why"]} for k in p.keys]})
    return rows


def _option_shown(ctx, opt, cache: dict) -> bool:
    """False when the option's show_if does not match this PC (no NVIDIA card: no backup brain tick)."""
    if opt["show_if"] == "nvidia":
        if "nvidia" not in cache:
            cache["nvidia"] = has_nvidia(ctx.world)
        return cache["nvidia"]
    return True


def option_rows(ctx, parts) -> list:
    """The ticks under each app on the choose page: one row per option this PC can use, unticked unless the
    contract's default says otherwise. An option already on is listed as installed (no tick needed)."""
    cache: dict = {}
    rows = []
    for p in parts:
        for o in p.options:
            if not _option_shown(ctx, o, cache):
                continue
            rows.append({"id": f"{p.id}.{o['id']}", "part": p.id, "part_title": p.title, "option": o["id"],
                         "label": o["label"], "about": o["about"], "size_mb": o["size_mb"],
                         "default": o["default"], "installed": option_on(ctx.state, p.id, o["id"])})
    return rows


def clean_options(ctx, ids, options) -> list:
    """The "part.option" ids that are real, belong to a chosen app and pass their show_if (the rest are dropped)."""
    chosen = {p.id: p for p in select(ctx.parts, ctx.platform, ids)[0]}
    cache: dict = {}
    out = []
    for oid in options or ():
        pid, _, name = str(oid).partition(".")
        part = chosen.get(pid)
        opt = next((o for o in part.options if o["id"] == name), None) if part else None
        if opt is not None and _option_shown(ctx, opt, cache) and oid not in out:
            out.append(oid)
    return out


def needs(ctx, ids, access=None) -> dict:
    """Page 2's questions for these parts (and the parts they need): one row per key (by its name, every app that
    uses it listed), one row per detail, and whether a PIN is needed. Values of keys are never included."""
    chosen, skipped, notes = select(ctx.parts, ctx.platform, ids)
    asked = set(ids)
    added = []
    for p in chosen:
        if p.id not in asked:
            because = [q.title for q in chosen if p.id in q.needs]
            added.append({"id": p.id, "title": p.title, "because": because})
    key_rows: dict = {}
    for p in chosen:
        for k in p.keys:
            row = key_rows.setdefault(k["env"], {"env": k["env"], "name": "", "need": "optional", "why": [],
                                                 "get_url": "", "test": "", "parts": [], "saved": False})
            row["name"] = row["name"] or k.get("name", "")
            row["get_url"] = row["get_url"] or k.get("get_url", "")
            row["test"] = row["test"] or k.get("test", "")
            if k["need"] == "required":
                row["need"] = "required"
            if k["why"] not in row["why"]:
                row["why"].append(k["why"])
            row["parts"].append(p.title)
    for row in key_rows.values():
        row["why"] = " ".join(row["why"])
        row["name"] = row["name"] or row["env"]
        row["saved"] = bool(ctx.world.get_user_env(row["env"]))
    input_rows: dict = {}
    for p in chosen:
        for i in p.inputs:
            row = input_rows.get(i["env"])
            if row is None:
                value = ctx.world.get_user_env(i["env"])
                row = input_rows[i["env"]] = {**i, "parts": [], "value": value or "", "saved": bool(value)}
            elif i["need"] == "required":
                row["need"] = "required"
            row["parts"].append(p.title)
    out = {"mode": ctx.mode, "platform": ctx.platform, "parts": [p.id for p in chosen],
           "titles": [p.title for p in chosen], "added": added, "notes": notes,
           "skipped": [{"part": p, "why": w} for p, w in skipped],
           "keys": list(key_rows.values()), "inputs": list(input_rows.values()),
           "options": option_rows(ctx, chosen),
           "pin": {"needed": False, "status": "off", "notice": []}}
    out["admin"] = admin_why(ctx, [p.id for p in chosen])
    if ctx.mode == "friend":
        access = access or ctx.access         # an update from the unzipped pack: the install folder's own record
        state = access.status()
        out["pin"] = {"needed": state != "ok", "status": state, "notice": list(friend.NOTICE),
                      "message": "" if state in ("ok", "not_activated") else access.message_for(state)}
    return out


def admin_why(ctx, ids) -> str:
    """Why the install asks Windows for permission once, or "" when it does not: making a sign-in task needs it."""
    if ctx.trial:
        return ""
    starts = [p.title for p in ctx.parts if p.id in ids and p.at_sign_in and p.runs_on(ctx.platform)]
    words = []
    if starts:
        words.append(f"{' and '.join(starts)} start{'s' if len(starts) == 1 else ''} when you sign in")
    if ctx.mode == "friend":
        words.append("Nova checks its access once an hour")
    if not words:
        return ""
    return ("Windows will ask you once for permission. It is needed to make the sign-in tasks: "
            + ", and ".join(words) + ".")


def _clean_input(row: dict, value: str) -> str:
    """The value to save for a detail, or Refused."""
    value = value.strip()
    if len(value) > MAX_INPUT or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise Refused("This is too long or has a line break.")
    kind = row["kind"]
    if kind == "choice":
        if value not in row["choices"]:
            raise Refused("Pick one of the choices.")
    elif kind in ("file", "folder"):
        if not (PureWindowsPath(value).is_absolute() or Path(value).is_absolute()) or '"' in value:
            raise Refused("Give the full path, like C:\\Program Files\\...")
    return value


def save_entries(ctx, payload) -> dict:
    """Save the typed keys and details from page 2 ({"keys": {ENV: value}, "inputs": {ENV: value}}). Everything is
    checked first; when one value is not right, nothing is saved. An empty value leaves that entry as it is."""
    out = {"ok": False, "saved": [], "problems": {}}
    if ctx.trial:
        out["problems"][""] = "A trial install saves no keys."
        return out
    if not isinstance(payload, dict):
        out["problems"][""] = "The window sent something Nova could not read. Nothing was saved."
        return out
    typed_keys = payload.get("keys") or {}
    typed_inputs = payload.get("inputs") or {}
    if not isinstance(typed_keys, dict) or not isinstance(typed_inputs, dict):
        out["problems"][""] = "The window sent something Nova could not read. Nothing was saved."
        return out
    key_envs = {k["env"] for p in ctx.parts for k in p.keys}
    input_rows = {i["env"]: i for p in ctx.parts for i in p.inputs}
    todo = []
    for env, value in typed_keys.items():
        if not isinstance(value, str) or not value.strip():
            continue
        if env not in key_envs:
            out["problems"][str(env)[:64]] = "No app asks for this key."
            continue
        value = value.strip()
        if len(value) > keys.MAX_KEY or any(ord(c) < 32 or ord(c) == 127 for c in value):
            out["problems"][env] = "That does not look like a key (it is too long or has a line break)."
            continue
        todo.append((env, value))
    for env, value in typed_inputs.items():
        if not isinstance(value, str) or not value.strip():
            continue
        row = input_rows.get(env)
        if row is None:
            out["problems"][str(env)[:64]] = "No app asks for this."
            continue
        try:
            todo.append((env, _clean_input(row, value)))
        except Refused as err:
            out["problems"][env] = str(err)
    if out["problems"]:
        return out
    data = ctx.state.read()
    saved = data.get(SAVED) if isinstance(data.get(SAVED), dict) else {}
    for env, value in todo:
        if env not in saved:
            saved[env] = {"had_before": bool(ctx.world.get_user_env(env))}
        try:
            ctx.world.set_user_env(env, value)
        except OSError as err:
            out["problems"][env] = str(err) or "Windows did not let it be saved."
            break
        out["saved"].append(env)
    ctx.state.set_flag(SAVED, saved)
    out["ok"] = not out["problems"]
    return out


# ---------------------------------------------------------------- the install, with progress

def _step_words(step) -> str:
    if step.kind == "venv":
        return "Making its own Python environment"
    if step.kind == "deps":
        return "Downloading its Python packages (a few minutes the first time)"
    if step.kind == "setup":
        if any("model" in a.lower() for a in step.argv):
            return "Downloading its models (this can take a while)"
        return "Running a setup step"
    if step.kind == "runtime":
        return "Checking the Microsoft Visual C++ runtime (installed if missing)"
    if step.kind == "task":
        return "Setting up the hourly access check" if not step.part else "Setting it to start when you sign in"
    return step.title


def merged_selection(ctx, new_ids) -> list:
    """The apps already installed, then the new ones: adding apps never drops one."""
    have = [i for i in (ctx.state.read().get("selected") or []) if isinstance(i, str)]
    return have + [i for i in new_ids if i not in have]


def install(ctx, ids, emit, skip_setup=False, desktop="", programs="", options=()) -> int:
    """Install these parts (and the parts they need) with one JSON event per step. The window draws one row per step
    from the "plan" event, then updates each row. A failed part stops there; the others go on. desktop and programs:
    also make the icons, the shortcuts and the Windows Settings entry at the end."""
    world = ctx.world
    plat = world.platform()
    plan = build_plan(ctx.parts, ctx.layout, plat, ids, friend=ctx.mode == "friend", user=world.account(),
                      python_exe=world.python_exe(), trial=ctx.trial, skip_setup=skip_setup,
                      options=clean_options(ctx, ids, options))
    if not plan.selected:
        emit({"event": "done", "ok": False, "results": {},
              "words": "Nothing was set up: none of the chosen apps runs on this PC."})
        return 1
    if not ctx.trial:
        why = guard.other_install(ctx, plan.selected)
        if why:
            emit({"event": "done", "ok": False, "results": {}, "words": why})
            return 1
    if ctx.mode == "friend" and not ctx.trial and ctx.access.status() != "ok":
        emit({"event": "done", "ok": False, "results": {},
              "words": ctx.access.block_message() or "Nova is not activated on this PC."})
        return 1
    by_id = {p.id: p for p in ctx.parts}
    finish = bool(desktop and programs) and plat == "windows"
    rows = [{"id": s.id, "part": s.part, "kind": s.kind, "words": _step_words(s)} for s in plan.steps]
    if finish:
        rows += [{"id": "suite:icons", "part": "", "kind": "suite", "words": "Making the icons"},
                 {"id": "suite:shortcuts", "part": "", "kind": "suite", "words": "Making the shortcuts"}]
        if not ctx.trial:
            rows.append({"id": "suite:uninstall", "part": "", "kind": "suite",
                         "words": "Adding Nova to Windows Settings, Apps"})
    emit({"event": "plan", "parts": [{"id": i, "title": by_id[i].title} for i in plan.selected],
          "steps": rows, "notes": plan.notes, "skipped": [{"part": p, "why": w} for p, w in plan.skipped]})
    if ctx.mode == "friend":
        ctx.state.set_flag("mode", "friend")

    def on_step(step, state, why=""):
        emit({"event": "step", "id": step.id, "part": step.part, "state": state, "why": why})

    logs = []
    results = apply_plan(world, plan, ctx.layout, ctx.parts, logs.append, on_step=on_step)
    ctx.state.record_install(plat, merged_selection(ctx, plan.selected), world.python_exe(), world.now())
    if finish:
        _finish(ctx, emit, desktop, programs)
    bad = {k: v for k, v in results.items() if v != "ok"}
    emit({"event": "done", "ok": not bad, "results": results,
          "words": "Everything is set up." if not bad else
          f"{len(bad)} app(s) did not finish. Press Retry next to them."})
    return 0 if not bad else 1


def _finish(ctx, emit, desktop, programs) -> None:
    def step(sid, fn):
        emit({"event": "step", "id": sid, "part": "", "state": "running", "why": ""})
        try:
            why = fn()
        except OSError as err:
            why = str(err) or "Windows did not allow it."
        emit({"event": "step", "id": sid, "part": "", "state": "failed" if why else "done", "why": why or ""})
    step("suite:icons", lambda: (make_icons(ctx) and None))
    step("suite:shortcuts", lambda: shortcuts(ctx, desktop, programs).get("why"))
    if not ctx.trial:
        step("suite:uninstall", lambda: register_uninstall(ctx).get("why"))


# ---------------------------------------------------------------- icons and shortcuts

def icon_dir(ctx) -> Path:
    return ctx.layout.data / "icons"


def make_icons(ctx) -> dict:
    return icons.write_icons(ctx.parts, icon_dir(ctx))


def suite_python(ctx) -> str:
    got = ctx.state.read().get("python")
    return got if isinstance(got, str) and got else ctx.world.python_exe()


def _pythonw(exe: str) -> str:
    p = PureWindowsPath(exe)
    return str(p.with_name("pythonw.exe")) if p.name.lower() == "python.exe" else exe


def window_arguments(ctx, extra: str = "") -> str:
    app = ctx.layout.suite_dir / "SuiteApp.ps1"
    return (f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{app}" -Root "{ctx.layout.root}" '
            f'-Python "{suite_python(ctx)}"' + (f" {extra}" if extra else ""))


def _file_name(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title).strip(" .")
    return " ".join(name.split())[:60] or "App"


def _app_shortcut_ok(path: str) -> bool:
    win = PureWindowsPath(path)
    return win.suffix.lower() == ".lnk" and win.parent.name in (APPS_FOLDER, OLD_APPS_FOLDER) and win.is_absolute()


def _drop_old_shortcut(ctx, old: str) -> None:
    """An upgrade: the "Suite" shortcut this installer made (it is in install.json's recorded list) goes, so there
    is only "Nova". A "Suite" shortcut that is not on that list is someone else's and stays."""
    if str(Path(old)) not in status.shortcuts(ctx):
        return
    if ctx.world.delete_file(old):
        status.forget_shortcut(ctx, old)


def shortcuts(ctx, desktop: str, programs: str) -> dict:
    """The "Nova" shortcut on the Desktop and in the Start menu (the window, with Nova's icon), and one Start
    menu shortcut per installed app (starts it, or opens its page), with the app's icon. Shortcuts of apps no longer
    installed are deleted. Made again on every install and update, so icons and paths stay current."""
    world = ctx.world
    if world.platform() != "windows":
        return {"ok": False, "why": "Shortcuts are only made on Windows."}
    icon_path = icon_dir(ctx)
    name = "Nova Trial.lnk" if ctx.trial else "Nova.lnk"
    old_name = "Suite Trial.lnk" if ctx.trial else "Suite.lnk"
    made, failed = [], []
    for folder in (desktop, programs):
        _drop_old_shortcut(ctx, str(PureWindowsPath(folder) / old_name))
        lnk = str(PureWindowsPath(folder) / name)
        why = status.note_shortcut(ctx, lnk)       # recorded first, so remove deletes exactly these
        if why:
            failed.append(lnk)
            continue
        ok = world.make_shortcut(lnk, "powershell.exe", window_arguments(ctx), str(ctx.layout.root),
                                 str(icon_path / "suite.ico"), "Your apps: Jarvis, Second Brain and your agents")
        (made if ok else failed).append(lnk)
    have = ctx.state.read().get("app_shortcuts")
    have = {k: v for k, v in have.items() if isinstance(v, str)} if isinstance(have, dict) else {}
    keep = {}
    py = _pythonw(suite_python(ctx))
    for part in ctx.selected():
        if not part.runs_on(ctx.platform) or ctx.trial:
            continue
        lnk = str(PureWindowsPath(programs) / APPS_FOLDER / (_file_name(part.title) + ".lnk"))
        old = have.get(part.id)
        if old and old != lnk and _app_shortcut_ok(old):
            world.delete_file(old)
        args = f'-E -s -m suite --root "{ctx.layout.root}" open {part.id}'
        if world.make_shortcut(lnk, py, args, str(ctx.layout.root), str(icon_path / f"{part.id}.ico"),
                               part.about[:200]):
            keep[part.id] = lnk
            made.append(lnk)
        else:
            failed.append(lnk)
    for pid, old in have.items():
        if pid not in keep and _app_shortcut_ok(old) and old not in keep.values():
            world.delete_file(old)
    ctx.state.set_flag("app_shortcuts", keep)
    return {"ok": not failed, "made": made, "failed": failed,
            "why": ("Windows did not let these shortcuts be made: " + ", ".join(failed)) if failed else ""}


def register_uninstall(ctx) -> dict:
    """Nova's entry in Windows Settings, Apps (for this user only: no administrator). Its Uninstall button opens
    the Nova window's "Remove Nova" question."""
    world = ctx.world
    if ctx.trial:
        return {"ok": False, "why": "A trial install is not added to Windows Settings."}
    if world.platform() != "windows":
        return {"ok": False, "why": "Only Windows has this entry."}
    info = updates.installed_pack(ctx.layout)
    have = info.get("version") if updates.valid_version(info.get("version")) else ""
    values = {"DisplayName": UNINSTALL_NAME, "DisplayIcon": str(icon_dir(ctx) / "suite.ico"),
              "UninstallString": "powershell.exe " + window_arguments(ctx, "-Uninstall"),
              "InstallLocation": str(ctx.layout.root), "Publisher": "Nova", "NoModify": 1, "NoRepair": 1}
    if have:
        values["DisplayVersion"] = updates.shown(have, info.get("label"))
    if not world.uninstall_entry_set(UNINSTALL_KEY, values):
        return {"ok": False, "why": "Windows did not let Nova be added to Settings, Apps."}
    ctx.state.set_flag("uninstall_entry", True)
    return {"ok": True, "why": ""}


# ---------------------------------------------------------------- the dashboard

def _todo_done(ctx, part, item) -> bool:
    done = ctx.state.part(part.id).get(TODO_DONE)
    if isinstance(done, list) and item["id"] in done:
        return True
    return bool(item.get("done")) and (Path(part.folder) / item["done"]).exists()


def _why_line(ctx, part, word, row, checks) -> str:
    if word == "Running":
        return "Running now." + (" Press Open to see its page." if part.page else "")
    if word == "Stopped":
        return "Not running. Press Start." + (" It also starts when you sign in." if part.at_sign_in else "")
    if word == "Needs attention":
        for c in checks:
            if c["part"] == part.id and c["status"] == "NOT YET":
                if c["id"].startswith(("key:", "input:")):
                    env = c["id"].split(":", 1)[1]
                    name = next((k.get("name") or k.get("label") for k in list(part.keys) + list(part.inputs)
                                 if k["env"] == env), "") or env
                    return f"Missing: {name}. Press Change keys."
                label = c["label"].split(": ", 1)[-1]
                return f"{label}: {c['note'] or 'not finished'}. Press Retry setup."
        return "Something is not finished."
    if word == "Trial":
        return "A trial install: it is set up but never started."
    return row.get("note") or ""


def dashboard(ctx, quick=False) -> dict:
    """The window's main page in one piece: a card per app (installed or not), the To do list, and the buttons."""
    s = status.statuses(ctx, quick=quick)
    by_row = {r["id"]: r for r in s["parts"]}
    installed = set(ctx.state.read().get("selected") or [])
    words = {"running": "Running", "stopped": "Stopped", "needs attention": "Needs attention", "off": "Switched off",
             "trial": "Trial"}
    pics = icon_dir(ctx)
    cards, todo = [], []
    for p in ctx.parts:
        row = by_row.get(p.id)
        if p.id in installed and row is not None:
            word = words.get(row["status"], row["status"])
            why = _why_line(ctx, p, word, row, s["checks"])
            can_start, can_stop = row["can_start"], row["can_stop"]
            version = row["version"]
        elif p.id in installed:
            word, why, can_start, can_stop, version = "Not for this PC", f"{p.title} does not run on this PC.", \
                False, False, ""
        else:
            word = "Not installed" if p.runs_on(ctx.platform) else "Not for this PC"
            why, can_start, can_stop, version = p.about, False, False, ""
        png = pics / f"{p.id}.png"
        cards.append({"id": p.id, "title": p.title, "about": p.about, "status": word, "why": why,
                      "installed": p.id in installed, "can_start": can_start, "can_stop": can_stop,
                      "can_remove": p.id in installed and not ctx.trial,
                      "page": p.page if word == "Running" else "", "has_page": bool(p.page),
                      "icon": str(png) if png.is_file() else "", "version": version,
                      "options": option_cards(ctx, p) if p.id in installed else []})
        if p.id in installed:
            for item in p.after_install:
                todo.append({"part": p.id, "part_title": p.title, "id": item["id"], "label": item["label"],
                             "why": item.get("why", ""), "done": _todo_done(ctx, p, item)})
    suite_png = pics / "suite.png"
    return {"mode": ctx.mode, "trial": ctx.trial, "access": s["access"], "message": s["message"],
            "platform": ctx.platform, "cards": cards, "todo": todo, "checks": s["checks"],
            "problems": s["problems"], "installed": len(installed),
            "can_add_apps": not ctx.trial and any(c["status"] == "Not installed" for c in cards),
            "can_change_keys": not ctx.trial and any(p.keys or p.inputs for p in ctx.selected()),
            "can_add_agent": s["can_add_agent"], "can_make_site": s["can_make_site"],
            "icon": str(suite_png) if suite_png.is_file() else ""}


def run_todo(ctx, part_id: str, todo_id: str, say=print) -> int:
    """Run one To do item (it talks to the person in its own window), and mark it done when it finishes well."""
    part = ctx.part(part_id)
    if part is None or part_id not in (ctx.state.read().get("selected") or []):
        say(f"{part_id} is not installed.")
        return 1
    item = next((i for i in part.after_install if i["id"] == todo_id), None)
    if item is None:
        say(f"{part.title} has no To do item called {todo_id}.")
        return 1
    if ctx.trial:
        say(status.TRIAL_NOTE)
        return 1
    blocked = ctx.access.block_message()
    if blocked:
        say(blocked)
        return 1
    say(f"{part.title}: {item['label']}")
    was_running = bool(item.get("stop_first")) and status.is_running(ctx, part)
    if was_running:
        ok, words = status.stop_part(ctx, part)
        say(words)
        if not ok:
            say(f"{part.title} has to be closed first. Close it, then try again.")
            return 1
    code = ctx.world.run_live(resolve_argv(part, item["run"], ctx.layout, ctx.platform), cwd=str(part.folder))
    if was_running:
        say(status.start_part(ctx, part)[1])
    # An item with a done file is done only when that file is there: its program can exit 0 without finishing
    # (closed early, a notice instead of the job, no microphone). Only an item without one goes by the exit code.
    if _todo_done(ctx, part, item) or (code == 0 and not item.get("done")):
        done = ctx.state.part(part.id).get(TODO_DONE)
        done = [d for d in done if isinstance(d, str)] if isinstance(done, list) else []
        if todo_id not in done:
            ctx.state.set_part(part.id, **{TODO_DONE: done + [todo_id]})
        say("Done.")
        return 0
    say("It did not finish. You can run it again from the To do list.")
    return 1


def _find_option(ctx, part_id: str, option_id: str):
    part = ctx.part(part_id)
    if part is None or part_id not in (ctx.state.read().get("selected") or []):
        raise Refused(f"{part.title if part else part_id} is not installed.")
    opt = next((o for o in part.options if o["id"] == option_id), None)
    if opt is None:
        raise Refused(f"{part.title} has no option called {option_id}.")
    return part, opt


def option_cards(ctx, part) -> list:
    """One entry per option of an installed app, for its dashboard card. A hidden one (no NVIDIA card) is listed
    only when it is already on, so it can still be removed."""
    cache: dict = {}
    out = []
    for o in part.options:
        on = option_on(ctx.state, part.id, o["id"])
        shown = _option_shown(ctx, o, cache)
        if not shown and not on:
            continue
        out.append({"id": o["id"], "label": o["label"], "about": o["about"], "size_mb": o["size_mb"],
                    "installed": on, "can_add": not on and not ctx.trial,
                    "can_remove": on and not ctx.trial})
    return out


def option_plan(ctx, part_id: str, option_id: str, way: str) -> dict:
    """What adding or removing one option would do (the window asks first on Remove). Changes nothing."""
    if way not in ("add", "remove"):
        raise Refused("Say add or remove.")
    if ctx.trial:
        raise Refused(status.TRIAL_NOTE)
    part, opt = _find_option(ctx, part_id, option_id)
    on = option_on(ctx.state, part_id, option_id)
    if way == "add" and on:
        raise Refused(f"{opt['label']} is already added to {part.title}.")
    if way == "add" and not _option_shown(ctx, opt, {}):
        raise Refused(f"{opt['label']} needs an NVIDIA graphics card, and this PC has none.")
    if way == "remove" and not on:
        raise Refused(f"{opt['label']} is not added to {part.title}.")
    restart = status.is_running(ctx, part)
    gb = f" about {opt['size_mb'] / 1000:.1f} GB" if opt["size_mb"] else ""
    if way == "add":
        words = f"This adds {opt['label']} to {part.title}" + (f" and downloads{gb}." if gb else ".")
    else:
        words = f"This removes {opt['label']} from {part.title}" + (f" and frees{gb}." if gb else ".")
    if restart:
        words += f" {part.title} is closed for a moment and started again."
    return {"part": part_id, "option": option_id, "label": opt["label"], "way": way, "size_mb": opt["size_mb"],
            "restart": restart, "words": words}


OPTION_LOCK = "option.lock"
OPTION_LOCK_STALE_S = 3 * 3600        # a lock left by a run that died is ignored after this long


def _take_option_lock(root: Path) -> Path | None:
    """One option change at a time per install: two runs would write the same download file. Returns the lock
    file, or None when another run holds it."""
    lock = Path(root) / "data" / OPTION_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                old = time.time() - lock.stat().st_mtime > OPTION_LOCK_STALE_S
            except OSError:
                old = True
            if not old:
                return None
            try:
                lock.unlink()
            except OSError:
                return None
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return lock
    return None


def option_change(ctx, part_id: str, option_id: str, way: str, say=print) -> dict:
    """Add or remove one option of an installed app: stop the app if it runs, run the option's commands in order,
    start the app again. Returns {"ok", "words"}. The choice is saved with the install state only when every
    command worked."""
    option_plan(ctx, part_id, option_id, way)   # refuses an unknown app, option or way before anything runs
    blocked = ctx.access.block_message()
    if blocked:
        raise Refused(blocked)
    part, opt = _find_option(ctx, part_id, option_id)
    lock = _take_option_lock(ctx.layout.root)
    if lock is None:
        return {"ok": False, "words": f"{opt['label']} is already being changed. Wait for that to finish, then "
                "press Refresh."}
    try:
        return _option_change(ctx, part, opt, part_id, option_id, way, say)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def _option_change(ctx, part, opt, part_id, option_id, way, say) -> dict:
    was_running = status.is_running(ctx, part)
    if was_running:
        ok, words = status.stop_part(ctx, part)
        say(words)
        if not ok:
            raise Refused(f"{part.title} has to be closed first. Close it, then try again.")
    ok = True
    last = ""
    try:
        for step in option_steps(part, opt, ctx.layout, ctx.platform, way):
            say(f"{step.title}...")
            ran = ctx.world.run(step.argv, cwd=step.cwd)
            if ran.code != 0:
                tail = [r for r in (ran.out or "").splitlines() if r.strip()][-6:]
                for line in tail:
                    say("    " + line)
                last = tail[-1].strip()[:200] if tail else ""
                ok = False
                break
    finally:
        if was_running:
            say(status.start_part(ctx, part)[1])
    if not ok:
        return {"ok": False, "words": f"{opt['label']} was not {'added' if way == 'add' else 'removed'}. What is "
                "done is kept; you can try again." + (f" Last message: {last}" if last else "")}
    set_option(ctx.state, part_id, option_id, way == "add")
    return {"ok": True, "words": f"{opt['label']} is {'added to' if way == 'add' else 'removed from'} {part.title}."
            + (f" {part.title} is running again." if was_running else "")}


def open_part(ctx, part_id: str, say=print) -> int:
    """An app's Start menu shortcut: start it if it is not running, then open its page if it has one."""
    part = ctx.part(part_id)
    if part is None:
        say(f"There is no part called {part_id}.")
        return 1
    ok, words = status.start_part(ctx, part)
    say(words)
    if ok and part.page:
        ctx.world.open_page(part.page)
    return 0 if ok else 1


# ---------------------------------------------------------------- remove one app

def _inside(path: Path, root: Path) -> bool:
    try:
        rel = Path(path).resolve().relative_to(Path(root).resolve())
    except (ValueError, OSError):
        return False
    return bool(rel.parts)


def _removable_folder(ctx, part) -> Path | None:
    """The part's own folder, when deleting it is safe: strictly inside the install folder, and not Nova's own
    folder, data or venvs (a part whose folder is the install folder itself keeps its files)."""
    folder, root = Path(part.folder), ctx.layout.root
    if not _inside(folder, root):
        return None
    resolved = folder.resolve()
    for keep in (ctx.layout.suite_dir, ctx.layout.data, ctx.layout.venvs):
        k = Path(keep).resolve()
        if resolved == k or _inside(resolved, k) or _inside(k, resolved):
            return None
    return folder


def _key_fate(ctx, envs, leaving: set) -> tuple[list, list]:
    """(removed, kept) for these key and detail names when the parts in leaving go: a value is removed only when this
    Suite saved it, it was not on the PC before, and no app that stays uses it."""
    data = ctx.state.read()
    saved = data.get(SAVED) if isinstance(data.get(SAVED), dict) else {}
    staying = [p for p in ctx.selected() if p.id not in leaving]
    removed, kept = [], []
    for env in envs:
        users = [p.title for p in staying if any(k["env"] == env for k in list(p.keys) + list(p.inputs))]
        rec = saved.get(env)
        if not ctx.world.get_user_env(env):
            continue
        if users:
            kept.append({"env": env, "why": f"{', '.join(users)} also uses it."})
        elif not isinstance(rec, dict):
            kept.append({"env": env, "why": "Nova did not save it, so it is left alone."})
        elif rec.get("had_before"):
            kept.append({"env": env, "why": "It was on this PC before Nova, so it is left alone."})
        else:
            removed.append(env)
    return removed, kept


def _envs(part) -> list:
    return list(dict.fromkeys([k["env"] for k in part.keys] + [i["env"] for i in part.inputs]))


def remove_plan(ctx, part_id: str) -> dict:
    """What removing this one app would do, or Refused. Changes nothing."""
    if ctx.trial:
        raise Refused("A trial install removes everything at once: run 'python -m suite remove'.")
    part = ctx.part(part_id)
    if part is None or part_id not in (ctx.state.read().get("selected") or []):
        raise Refused(f"{part.title if part else part_id} is not installed.")
    needed_by = [p.title for p in ctx.selected() if part_id in p.needs and p.id != part_id]
    if needed_by:
        raise Refused(f"{', '.join(needed_by)} needs {part.title}. Remove {' and '.join(needed_by)} first.")
    entry = ctx.state.part(part_id)
    removed, kept = _key_fate(ctx, _envs(part), {part_id})
    folder = _removable_folder(ctx, part)
    venv = ctx.layout.venv(part_id)
    shortcut = (ctx.state.read().get("app_shortcuts") or {}).get(part_id)
    return {"part": part_id, "title": part.title, "running": status.is_running(ctx, part),
            "task": entry.get("task_name") if entry.get("task") else "",
            "venv": str(venv) if venv.exists() else "", "folder": str(folder) if folder and folder.exists() else "",
            "keys_removed": removed, "keys_kept": kept,
            "shortcut": shortcut if isinstance(shortcut, str) and _app_shortcut_ok(shortcut) else ""}


def remove_part(ctx, part_id: str, say=print) -> dict:
    """Remove one app: stop it, delete its sign-in task, its shortcut, its Python environment, its folder and the
    keys only it used (and only ones Nova saved). The other apps keep running."""
    plan = remove_plan(ctx, part_id)
    part = ctx.part(part_id)
    world = ctx.world
    out = {**plan, "ok": False, "left": [], "words": ""}
    if plan["running"]:
        ok, words = status.stop_part(ctx, part)
        say(words)
        if not ok:
            out["words"] = f"{part.title} did not stop, so nothing was removed. Close it, then try again."
            return out
    name = status._drop_task(ctx, part_id, ctx.state.read()["parts"].get(part_id))
    if name:
        out["words"] = (f"Windows did not let the sign-in task '{name}' be removed, so nothing else was removed. "
                        "Delete it in Task Scheduler, then try again.")
        return out
    if plan["shortcut"] and not world.delete_file(plan["shortcut"]):
        out["left"].append(plan["shortcut"])
    for folder in (plan["venv"], plan["folder"]):
        if folder and not world.delete_tree(folder):
            out["left"].append(folder)
    for env in plan["keys_removed"]:
        if not world.delete_user_env(env):
            out["left"].append(env)
    data = ctx.state.read()
    data["selected"] = [i for i in data["selected"] if i != part_id]
    data["parts"].pop(part_id, None)
    if isinstance(data.get(SAVED), dict):
        for env in plan["keys_removed"]:
            if env not in out["left"]:
                data[SAVED].pop(env, None)
    if isinstance(data.get("app_shortcuts"), dict):
        data["app_shortcuts"].pop(part_id, None)
    ctx.state.save(data)
    out["ok"] = not out["left"]
    out["words"] = (f"{part.title} is removed." if out["ok"] else
                    f"{part.title} is removed, but these could not be deleted: {', '.join(out['left'])}. Delete "
                    "them by hand, or sign out and try again.")
    return out


# ---------------------------------------------------------------- remove the whole of Nova

def _all_envs(ctx) -> list:
    data = ctx.state.read()
    saved = data.get(SAVED) if isinstance(data.get(SAVED), dict) else {}
    names = [e for p in ctx.selected() for e in _envs(p)] + list(saved)
    return list(dict.fromkeys(names))


def _can_delete_root(ctx) -> bool:
    root = ctx.layout.root
    return ((root / "suite" / "__main__.py").is_file() and (root / "data" / "install.json").is_file()
            and safe_cleanup_folder(str(root)))


def remove_all_plan(ctx) -> dict:
    if ctx.trial:
        raise Refused("A trial install is removed with 'python -m suite remove' (then delete its folder).")
    leaving = {p.id for p in ctx.selected()}
    removed, kept = _key_fate(ctx, _all_envs(ctx), leaving)
    data = ctx.state.read()
    task_names = [e.get("task_name") or tasks.task_name(pid) for pid, e in sorted(data["parts"].items())
                  if isinstance(e, dict) and e.get("task")]
    if data.get("check_task"):
        task_names.append(status._check_name(ctx))
    app_lnks = [v for v in (data.get("app_shortcuts") or {}).values() if isinstance(v, str) and _app_shortcut_ok(v)]
    return {"titles": [p.title for p in ctx.selected()], "tasks": task_names,
            "shortcuts": status.shortcuts(ctx) + app_lnks, "keys_removed": removed, "keys_kept": kept,
            "folder": str(ctx.layout.root), "folder_deleted": _can_delete_root(ctx),
            "settings_entry": bool(data.get("uninstall_entry"))}


def remove_all(ctx, say=print) -> dict:
    """Remove Nova: stop every app, delete its tasks, shortcuts, the Settings entry and the keys only it
    saved, then delete its folder a few seconds after this command ends (the window closes first)."""
    plan = remove_all_plan(ctx)
    world = ctx.world
    out = {**plan, "ok": False, "left": [], "words": ""}
    lines = []
    if status.remove(ctx, lines.append) != 0:
        out["words"] = ("Windows did not let everything be removed, so Nova folder is kept. " +
                        " ".join(lines[-2:]))
        return out
    data = ctx.state.read()
    for lnk in (data.get("app_shortcuts") or {}).values():
        if isinstance(lnk, str) and _app_shortcut_ok(lnk) and not world.delete_file(lnk):
            out["left"].append(lnk)
    ctx.state.set_flag("app_shortcuts", {})
    for env in plan["keys_removed"]:
        if not world.delete_user_env(env):
            out["left"].append(env)
    if world.uninstall_entry_get(UNINSTALL_KEY) is not None:
        world.uninstall_entry_remove(UNINSTALL_KEY)
    ctx.state.set_flag("uninstall_entry", False)
    later = plan["folder_deleted"] and world.delete_folder_later(str(ctx.layout.root))
    out["ok"] = not out["left"]
    out["folder_deleted"] = bool(later)
    words = "Nova is removed."
    if later:
        words += " Its folder is deleted a few seconds after this window closes."
    else:
        words += f" To finish, delete the folder {ctx.layout.root}."
    if out["left"]:
        words += " These could not be removed: " + ", ".join(out["left"]) + "."
    out["words"] = words
    return out


def emit_json(data) -> None:
    print(json.dumps(data, ensure_ascii=True), flush=True)
