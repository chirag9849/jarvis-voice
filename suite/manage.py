"""The friend-first window's commands (2026-12-10): what to ask before an install, saving keys and details, the
install with progress, the dashboard, the To do list, icons and shortcuts, the Windows Settings entry, and removing
one app or the whole of Nova.

The window (SuiteApp.ps1) only draws. Every answer here is plain data for JSON. Every change goes through the World.
No key value is ever printed, logged or returned: only the names of keys and whether they are saved.
"""
from __future__ import annotations

import contextlib
import os
import re
import time
import tomllib
from pathlib import Path, PureWindowsPath

from . import friend, guard, icons, keys, status, tasks, updates, usage
from .layout import install_lock, install_working, read_json, write_json
from .plan import (apply_plan, build_plan, option_on, option_steps, resolve_argv, select, set_option,
                   venv_looks_made)
from .world import has_nvidia, safe_cleanup_folder

UNINSTALL_KEY = "Suite"               # the registry key under Uninstall: an ID, kept so an older install is found again
UNINSTALL_NAME = "Nova"               # what Windows Settings, Apps shows
APPS_FOLDER = "Nova apps"             # Start menu folder for the apps' own shortcuts (2026-12-13: was "Suite apps")
OLD_APPS_FOLDER = "Suite apps"        # the old folder name: its shortcuts are still ours to move or delete
SAVED = "saved_env"                   # install.json: {env: {"had_before": bool}} for every key or detail Nova saved
TODO_DONE = "todo_done"               # install.json parts[<id>]: the To do items finished
MAX_INPUT = 400
PENDING = "pending.json"              # data/: the apps of an install that has not finished {"parts": "a,b", "options":
                                      # "a.x"} (written by the window before it starts), so it can go on later

# The codes an install can end with that this package gives itself. InstallLog.ps1 has the words for every code, also
# for the ends that happen before or after Python (no permission, stopped by an antivirus, ...).
CRASHED = "NOVA-15"
BAD_COMMAND = "NOVA-18"
DAMAGED = "NOVA-19"
REFUSED = "NOVA-20"
SOME_FAILED = "NOVA-21"

WORKING = ("Another Nova install is still working on this PC (it goes on when its window is closed). Give it a few "
           "minutes, then press Try again.")
DAMAGED_RECORD = ("Nova's own record of this install cannot be read (the PC may have lost power while it was written), so "
                  "nothing was changed. Delete this file, then start the Nova installer again: {path}. Your keys, your PIN "
                  "and what is downloaded stay.")
MIN_FREE_MB = 1000                    # below this not even the smallest app's Python packages fit


def not_now(ctx, root=None) -> str:
    """Why an install cannot start at this moment, in plain words, or "" when it can: another one is working in this
    folder, or the disk is nearly full."""
    root = Path(root or ctx.layout.root)
    if install_working(root / "data"):
        return WORKING
    free = ctx.world.free_mb(str(root))
    if free is not None and free < MIN_FREE_MB:
        return (f"The disk is nearly full: {free} MB is free, and the apps need at least {MIN_FREE_MB // 1000} GB (Jarvis "
                "about 3 GB). Free some space, then try again.")
    return ""


class Refused(Exception):
    """A request that cannot be done, in plain words. Nothing was changed."""


# ---------------------------------------------------------------- before an install

def _titles(ctx, ids) -> list:
    by_id = {p.id: p.title for p in ctx.parts}
    return [by_id.get(i, i) for i in ids]


FIRST = ("jarvis", "second-brain")     # shown before the agents on every page


def _shown_order(ctx, installed=()) -> list:
    """The apps in the order a person sees them: the installed ones, Jarvis, Second Brain, then the agents by name."""
    return sorted(ctx.parts, key=lambda p: (p.id not in installed,
                                            FIRST.index(p.id) if p.id in FIRST else len(FIRST), p.title.lower()))


def _in_order(ctx, ids) -> list:
    return [p.id for p in _shown_order(ctx) if p.id in ids]


def _and(names) -> str:
    """"A", "A and B", "A, B and C"."""
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def part_rows(ctx, icon_dir=None) -> list:
    """Page 1's cards: every part, whether it is installed, runs here, and its picture (written to icon_dir)."""
    made = icons.write_icons(ctx.parts, icon_dir) if icon_dir else {}
    installed = set(ctx.state.read().get("selected") or [])
    rows = []
    opts = {r["part"]: [] for r in option_rows(ctx, ctx.parts)}
    for r in option_rows(ctx, ctx.parts):
        opts[r["part"]].append(r)
    for p in _shown_order(ctx):
        rows.append({"options": opts.get(p.id, []), "id": p.id, "title": p.title, "about": p.about, "default_on": p.default_on, "needs": p.needs,
                     "needs_titles": _titles(ctx, p.needs), "platforms": p.platforms,
                     "runs_here": p.runs_on(ctx.platform), "installed": p.id in installed,
                     "icon": made.get(p.id, {}).get("png", ""), "page": p.page,
                     "keys": [{"env": k["env"], "need": k["need"], "why": k["why"]} for k in p.keys]})
    return rows


def _option_shown(ctx, opt, cache: dict) -> bool:
    """False when the option's show_if does not match this PC (an NVIDIA-only option without the card)."""
    if opt["show_if"] == "nvidia":
        if "nvidia" not in cache:
            cache["nvidia"] = has_nvidia(ctx.world)
        return cache["nvidia"]
    return True


def is_switch(opt) -> bool:
    """An option that downloads nothing is only a setting: the window says on and off, not added and removed."""
    return not opt["size_mb"]


def _option_now(ctx, part, opt) -> bool:
    """Is it on? An option with a config_key: what the app's config.toml says, since the app can switch it too.
    No such file, not readable, or the key isn't in it: Nova's own note."""
    if opt["config_key"]:
        section, _, key = opt["config_key"].partition(".")
        try:
            value = tomllib.loads((Path(part.folder) / "config.toml").read_text(encoding="utf-8-sig"))[section][key]
        except (OSError, ValueError, KeyError, TypeError):
            value = None
        if isinstance(value, bool):
            return value
    return option_on(ctx.state, part.id, opt["id"])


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
                         "switch": is_switch(o), "default": o["default"], "installed": _option_now(ctx, p, o)})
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


def needs(ctx, ids, access=None, rehearsal=False) -> dict:
    """Page 2's questions for these parts (and the parts they need): one row per key (a key several apps share is one
    row, keys.key_rows), one row per detail Nova cannot find by itself, and whether a PIN is needed. What an app cannot
    run without comes first. Values of keys are never included. rehearsal: the install folder is a trial that may install
    (State.rehearsal): it uses no PIN, and its switched-off tasks need no permission."""
    chosen, skipped, notes = select(ctx.parts, ctx.platform, ids)
    asked = set(ids)
    added = []
    for p in chosen:
        if p.id not in asked:
            because = [q.title for q in chosen if p.id in q.needs]
            added.append({"id": p.id, "title": p.title, "because": because})
    key_rows = [{**r, "parts": r["titles"], "ids": r["parts"]}
                for r in keys.key_rows(chosen, ctx.world, ctx.parts)]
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
    # what the part finds by itself is asked only when it is not on this PC (and shown when it was set by hand before)
    found: dict = {}
    for env, row in list(input_rows.items()):
        what = row.get("find")
        if what and not row["saved"]:
            if what not in found:
                found[what] = ctx.world.browser() if what == "browser" else ""
            if found[what]:
                del input_rows[env]
    details = sorted(input_rows.values(), key=lambda r: r["need"] != "required")
    out = {"mode": ctx.mode, "platform": ctx.platform, "parts": [p.id for p in chosen],
           "titles": [p.title for p in chosen], "added": added, "notes": notes,
           "skipped": [{"part": p, "why": w} for p, w in skipped],
           "keys": key_rows, "inputs": details,
           "options": option_rows(ctx, chosen),
           "pin": {"needed": False, "status": "off", "notice": []}}
    out["admin"] = "" if rehearsal else admin_why(ctx, [p.id for p in chosen])
    if ctx.mode == "friend" and not rehearsal:
        access = access or ctx.access         # an update from the unzipped pack: the install folder's own record
        access.refresh_if_lapsed()            # activated here, not checked for days: ask the service, not the person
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
        words.append(f"{_and(p.title for p in _shown_order(ctx) if p.title in starts)} start{'s' if len(starts) == 1 else ''} when you sign in")
    if ctx.mode == "friend":
        words.append("Nova checks its access once an hour")
    if not words:
        return ""
    return ("Windows will ask once for your permission: choose Yes. It is needed for this: "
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
    """Save the typed keys and details from page 2 ({"keys": {ENV: value}, "inputs": {ENV: value}, "parts": [ids]}).
    Everything is checked first; when one value is not right, nothing is saved. An empty value leaves that entry as it
    is. A key the apps share is saved for each app in "parts" (without it: the installed apps), except for one that has
    a different key of its own."""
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
    ids = payload.get("parts")
    sharing = [p for p in ctx.parts if p.id in ids] if isinstance(ids, list) else ctx.selected()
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
        todo += [(name, value) for name in keys.shared_twins(ctx.world, env, sharing, ctx.parts)]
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


def fill_shared_keys(ctx, parts) -> list:
    """An app added next to one that already has the shared key gets it too, without being asked (never in a trial).
    Recorded like a typed key, so removing the app takes it away again."""
    if ctx.trial:
        return []
    try:
        done = keys.fill_shared(ctx.world, parts, ctx.parts)
    except OSError:
        return []                # Windows said no: the app then says which key it needs
    if done:
        data = ctx.state.read()
        saved = data.get(SAVED) if isinstance(data.get(SAVED), dict) else {}
        ctx.state.set_flag(SAVED, {**{env: {"had_before": False} for env in done}, **saved})
    return done


def entry_names(ctx, envs) -> list:
    """Plain names for these key and detail names, for a person to read ("Claude API key", never ANTHROPIC_API_KEY)."""
    names = {k["env"]: k.get("name") or k.get("label") or k["env"]
             for p in ctx.parts for k in list(p.keys) + list(p.inputs)}
    return list(dict.fromkeys(names.get(e, e) for e in envs))


# ---------------------------------------------------------------- the install, with progress

def _step_words(step) -> str:
    if step.kind == "venv":
        return "Making its own folder"
    if step.kind == "deps":
        return "Downloading what it needs (a few minutes the first time)"
    if step.kind == "setup":
        if any("model" in a.lower() for a in step.argv) and "--remove-backup" not in step.argv:
            return "Downloading its bigger files (this can take a while)"
        return "Getting it ready"
    if step.kind == "runtime":
        return "Checking a free part from Microsoft that the apps need"
    if step.kind == "task":
        return "Setting up the hourly check of your access" if not step.part else "Setting it to start when you sign in"
    return step.title


def merged_selection(ctx, new_ids) -> list:
    """The apps already installed, then the new ones: adding apps never drops one."""
    have = [i for i in (ctx.state.read().get("selected") or []) if isinstance(i, str)]
    return have + [i for i in new_ids if i not in have]


def install(ctx, ids, emit, skip_setup=False, desktop="", programs="", options=()) -> int:
    """Install these parts (and the parts they need) with one JSON event per step. The window draws one row per step
    from the "plan" event, then updates each row. A failed part stops there; the others go on. desktop and programs:
    also make the icons, the shortcuts and the Windows Settings entry at the end. One install at a time in a folder."""
    why = not_now(ctx)
    if not why:
        with install_lock(ctx.layout.data) as free:
            if free:
                return _install(ctx, ids, emit, skip_setup, desktop, programs, options)
        why = WORKING
    emit({"event": "done", "ok": False, "results": {}, "code": REFUSED, "words": why})
    return 1


def _install(ctx, ids, emit, skip_setup, desktop, programs, options) -> int:
    world = ctx.world
    plat = world.platform()
    plan = build_plan(ctx.parts, ctx.layout, plat, ids, friend=ctx.mode == "friend", user=world.account(),
                      python_exe=world.python_exe(), trial=ctx.trial, skip_setup=skip_setup,
                      options=clean_options(ctx, ids, options))
    if not plan.selected:
        emit({"event": "done", "ok": False, "results": {}, "code": REFUSED,
              "words": "Nothing was set up: none of the chosen apps runs on this PC."})
        return 1
    if not ctx.trial:
        why = guard.other_install(ctx, plan.selected)
        if why:
            emit({"event": "done", "ok": False, "results": {}, "code": REFUSED, "words": why})
            return 1
    if ctx.mode == "friend" and not ctx.trial and ctx.access.status() != "ok":
        emit({"event": "done", "ok": False, "results": {}, "code": REFUSED,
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
    try:
        pics = make_icons(ctx)          # first, so every row has its picture also when the window did not make them
    except OSError:
        pics = {}
    emit({"event": "plan", "parts": [{"id": i, "title": by_id[i].title, "icon": pics.get(i, {}).get("png", "")}
                                     for i in _in_order(ctx, plan.selected)],
          "steps": rows, "notes": plan.notes, "skipped": [{"part": p, "why": w} for p, w in plan.skipped]})
    if ctx.mode == "friend":
        ctx.state.set_flag("mode", "friend")

    def on_step(step, state, why=""):
        emit({"event": "step", "id": step.id, "part": step.part, "state": state, "why": why})

    had = set(ctx.state.read().get("selected") or [])
    if finish and not had:
        # The Nova icon first: when this install is cut short and its window closed, there is a way back in. The icons,
        # shortcuts and the Settings entry are made (again) at the end, when there is something to start.
        with contextlib.suppress(OSError):
            shortcuts(ctx, desktop, programs)
    fill_shared_keys(ctx, [by_id[i] for i in plan.selected])
    logs = []
    results = apply_plan(world, plan, ctx.layout, ctx.parts, logs.append, on_step=on_step)
    ctx.state.record_install(plat, merged_selection(ctx, plan.selected), world.python_exe(), world.now())
    if finish:
        _finish(ctx, emit, desktop, programs)
    _settle_pending(ctx, results, plan.selected, options)
    bad = {k: v for k, v in results.items() if v != "ok"}
    words = "Everything is set up." if not bad else f"{len(bad)} app(s) did not finish. Press Retry next to them."
    # an install over an app that runs: it still runs the files from before (this step may be elevated, so it starts none)
    old = [by_id[i].title for i in plan.selected if i in had and status.is_running(ctx, by_id[i])]
    if old:
        words += (f" {' and '.join(old)} {'is' if len(old) == 1 else 'are'} still running the version from before: press "
                  "Stop, then Start, on the dashboard.")
    emit({"event": "done", "ok": not bad, "results": results, "words": words, "code": SOME_FAILED if bad else ""})
    return 0 if not bad else 1


def pending(ctx) -> dict:
    """The apps (and add-ons) chosen for an install that has not finished: {"parts": [...], "options": [...]}."""
    data = read_json(ctx.layout.data / PENDING)
    data = data if isinstance(data, dict) else {}

    def ids(name):
        value = data.get(name)
        return list(dict.fromkeys(i.strip() for i in value.split(",") if i.strip())) if isinstance(value, str) else []
    have = {p.id for p in ctx.parts if p.runs_on(ctx.platform)}
    parts = [i for i in ids("parts") if i in have]
    return {"parts": parts, "options": [o for o in ids("options") if o.split(".", 1)[0] in parts]}


def _settle_pending(ctx, results, selected, options) -> None:
    """After an install: what finished is no longer waiting, what did not finish is. A file that cannot be written only
    costs the "Go on" button, never the install."""
    was = pending(ctx)
    ok = {i for i in selected if results.get(i, "ok") == "ok"}
    left = [i for i in was["parts"] if i not in ok]
    left += [i for i in selected if i not in ok and i not in left]
    opts = [o for o in dict.fromkeys(was["options"] + [str(o) for o in options or ()]) if o.split(".", 1)[0] in left]
    path = ctx.layout.data / PENDING
    try:
        if left:
            write_json(path, {"parts": ",".join(left), "options": ",".join(opts)})
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _how_far(ctx, part) -> str:
    """How far an app that is not finished got, from what is really there."""
    entry = ctx.state.part(part.id)
    if entry.get("deps"):
        return "Not finished. The parts it runs on are downloaded; the last steps are still to do."
    if venv_looks_made(ctx.layout, part.id, ctx.platform):
        return "Not finished. Its folder is made; the parts it runs on are still to be downloaded."
    return "Not finished. Its files are copied; nothing of it is set up yet."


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


def _todo_shown(ctx, part, item) -> bool:
    """A step that names an option belongs to it: it shows only while that option is on."""
    opt = next((o for o in part.options if o["id"] == item.get("option")), None)
    return opt is None or _option_now(ctx, part, opt)


def _why_line(ctx, part, word, row, checks) -> str:
    if word == "Running":
        if part.without_keys and set(status.missing_keys(ctx, part)) & {k["env"] for k in part.keys}:
            return part.without_keys + " Add it with Change keys."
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
                return f"{label[:1].upper()}{label[1:]}: {c['note'] or 'not finished'}. Open Setup checks below and press Fix."
        return "Something is not finished."
    if word == "Trial":
        return "A trial install: it is set up but never started."
    return row.get("note") or ""


def _action(part, checks, todo) -> str:
    """What "Needs attention" asks for, in a few words ("Sign in to Outlook"), or "" when the app gives nothing."""
    open_ = [c for c in checks if c["part"] == part.id and c["status"] == "NOT YET"]
    for c in open_:
        kind, _, env = c["id"].partition(":")
        if kind in ("key", "input"):
            name = next((k.get("name") or k.get("label") for k in list(part.keys) + list(part.inputs) if k["env"] == env), "")
            return f"Add: {name or env}"
    # Jarvis's own steps only make him hear better: he works without them, so they are never what is wrong
    step = next((t["label"] for t in todo if t["part"] == part.id and part.id != "jarvis" and not t["done"]), "")
    return step or next((c["label"].split(": ", 1)[-1][:1].upper() + c["label"].split(": ", 1)[-1][1:] for c in open_), "")


def dashboard(ctx, quick=False) -> dict:
    """The window's main page in one piece: a card per app (installed or not), the To do list, and the buttons."""
    s = status.statuses(ctx, quick=quick)
    by_row = {r["id"]: r for r in s["parts"]}
    installed = set(ctx.state.read().get("selected") or [])
    words = {"running": "Running", "stopped": "Stopped", "needs attention": "Needs attention", "off": "Switched off",
             "trial": "Trial"}
    pics = icon_dir(ctx)
    waiting = pending(ctx)
    cards, todo = [], []
    for p in _shown_order(ctx, installed):
        row = by_row.get(p.id)
        if p.id in installed and row is not None:
            word = words.get(row["status"], row["status"])
            why = _why_line(ctx, p, word, row, s["checks"])
            can_start, can_stop = row["can_start"], row["can_stop"]
            version = row["version"]
        elif p.id in installed:
            word, why, can_start, can_stop, version = "Not for this PC", f"{p.title} does not run on this PC.", \
                False, False, ""
        elif p.id in waiting["parts"]:
            word, why, can_start, can_stop, version = "Not finished", _how_far(ctx, p), False, False, ""
        else:
            word = "Not installed" if p.runs_on(ctx.platform) else "Not for this PC"
            why, can_start, can_stop, version = p.about, False, False, ""
        png = pics / f"{p.id}.png"
        cards.append({"id": p.id, "title": p.title, "about": p.about, "status": word, "why": why,
                      "installed": p.id in installed, "pending": p.id in waiting["parts"], "can_start": can_start, "can_stop": can_stop,
                      "can_remove": p.id in installed and not ctx.trial,
                      "page": p.page if word == "Running" else "", "has_page": bool(p.page),
                      "icon": str(png) if png.is_file() else "", "version": version,
                      "options": option_cards(ctx, p) if p.id in installed else []})
        if p.id in installed:
            for item in p.after_install:
                if not _todo_shown(ctx, p, item):
                    continue
                todo.append({"part": p.id, "part_title": p.title, "id": item["id"], "label": item["label"],
                             "why": item.get("why", ""), "done": _todo_done(ctx, p, item)})
        cards[-1]["action"] = _action(p, s["checks"], todo) if word == "Needs attention" else ""
    suite_png = pics / "suite.png"
    return {"mode": ctx.mode, "trial": ctx.trial, "access": s["access"], "message": s["message"],
            "platform": ctx.platform, "cards": cards, "todo": todo, "checks": s["checks"],
            "problems": s["problems"], "installed": len(installed),
            "pending": {**waiting, "titles": _titles(ctx, waiting["parts"]),
                        "working": bool(waiting["parts"]) and install_working(ctx.layout.data)},
            "can_add_apps": not ctx.trial and any(c["status"] == "Not installed" for c in cards),
            "can_change_keys": not ctx.trial and any(p.keys or p.inputs for p in ctx.selected()),
            "can_add_agent": s["can_add_agent"], "can_make_site": s["can_make_site"],
            # the switch for the daily use counts; None where nothing is ever sent (no invite, a trial)
            "usage": {"on": usage.switched_on(ctx)} if ctx.mode == "friend" and not ctx.trial else None,
            "icon": str(suite_png) if suite_png.is_file() else ""}


def start_apps(ctx, ids, wait_s: float = 20) -> dict:
    """The end of an install, "Start them now": start these installed apps, one after the other, and say for each one
    whether it runs, or plainly why not. The first start of a fresh install is slow, so it waits longer than Start."""
    if ctx.mode == "friend":
        ctx.access.refresh_if_lapsed()
    rows = []
    for part in ctx.selected():
        if part.id in ids and part.runs_on(ctx.platform):
            ok, words = status.start_part(ctx, part, wait_s)
            rows.append({"id": part.id, "title": part.title, "ok": ok, "words": words})
    up = [r["title"] for r in rows if r["ok"]]
    words = [f"{_and(up)} {'is' if len(up) == 1 else 'are'} running."] if up else []
    words += list(dict.fromkeys(r["words"] for r in rows if not r["ok"]))
    return {"ok": bool(rows) and len(up) == len(rows), "rows": rows,
            "words": " ".join(words) or "None of these apps is installed yet, so none was started."}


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
    tell = say

    def say(words):
        """The window that reads these words may be closed by now: the step and the restart still have to happen."""
        try:
            tell(words)
        except OSError:
            pass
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
        on = _option_now(ctx, part, o)
        shown = _option_shown(ctx, o, cache)
        if not shown and not on:
            continue
        out.append({"id": o["id"], "label": o["label"], "about": o["about"], "size_mb": o["size_mb"],
                    "switch": is_switch(o), "installed": on, "can_add": not on and not ctx.trial,
                    "can_remove": on and not ctx.trial})
    return out


def option_plan(ctx, part_id: str, option_id: str, way: str) -> dict:
    """What adding or removing one option would do (the window asks first on Remove). Changes nothing."""
    if way not in ("add", "remove"):
        raise Refused("Say add or remove.")
    if ctx.trial:
        raise Refused(status.TRIAL_NOTE)
    part, opt = _find_option(ctx, part_id, option_id)
    on = _option_now(ctx, part, opt)
    switch = is_switch(opt)
    if way == "add" and on:
        raise Refused(f"{opt['label']} is already {'on in' if switch else 'added to'} {part.title}.")
    if way == "add" and not _option_shown(ctx, opt, {}):
        raise Refused(f"{opt['label']} needs an NVIDIA graphics card, and this PC has none.")
    if way == "remove" and not on:
        raise Refused(f"{opt['label']} is not {'on in' if switch else 'added to'} {part.title}.")
    restart = status.is_running(ctx, part)
    gb = f" about {opt['size_mb'] / 1000:.1f} GB" if opt["size_mb"] else ""
    if switch:
        words = f"This turns {opt['label']} {'on' if way == 'add' else 'off'} in {part.title}."
    elif way == "add":
        words = f"This adds {opt['label']} to {part.title}" + (f" and downloads{gb}." if gb else ".")
    else:
        words = f"This removes {opt['label']} from {part.title}" + (f" and frees{gb}." if gb else ".")
    if restart:
        words += f" {part.title} is closed for a moment and started again."
    return {"part": part_id, "option": option_id, "label": opt["label"], "way": way, "size_mb": opt["size_mb"], "switch": switch,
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
        did = ("turned " + ("on" if way == "add" else "off")) if is_switch(opt) else ("added" if way == "add" else "removed")
        return {"ok": False, "words": f"{opt['label']} was not {did}. What is "
                "done is kept; you can try again." + (f" Last message: {last}" if last else "")}
    set_option(ctx.state, part_id, option_id, way == "add")
    now = ("on in" if way == "add" else "off in") if is_switch(opt) else ("added to" if way == "add" else "removed from")
    return {"ok": True, "words": f"{opt['label']} is {now} {part.title}."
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
        name = entry_names(ctx, [env])[0]
        if users:
            kept.append({"env": env, "name": name, "why": f"{', '.join(users)} also uses it."})
        elif not isinstance(rec, dict):
            kept.append({"env": env, "name": name, "why": "Nova did not save it, so it is left alone."})
        elif rec.get("had_before"):
            kept.append({"env": env, "name": name, "why": "It was on this PC before Nova, so it is left alone."})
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
            "keys_removed": removed, "names_removed": entry_names(ctx, removed), "keys_kept": kept,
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
        out["words"] = (f"Windows did not let '{name}' be removed (it starts the app when you sign in), so nothing "
                        "else was removed. Open Task Scheduler from the Start menu, delete it there, then try again.")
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
    _settle_pending(ctx, {}, [part_id], ())        # an app that is removed is not waiting to be installed either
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
            "shortcuts": status.shortcuts(ctx) + app_lnks, "keys_removed": removed, "names_removed": entry_names(ctx, removed), "keys_kept": kept,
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
    if not ctx.trial:          # a trial never showed a notification, and a real install may be on this PC too
        world.notify_forget()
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
    print(status.as_json(data), flush=True)
