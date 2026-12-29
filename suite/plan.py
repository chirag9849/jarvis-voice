"""The install plan as data (venvs, requirements, setup steps, sign-in tasks), and the code that carries it out.

build_plan only reads. apply_plan changes the PC, and only through a World, so tests can fake it.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from . import tasks
from .contract import Part
from .layout import Layout
from .state import State
from .world import World


# The newest Python the apps' packages have ready-made files for (checked on PyPI 21 Dec 2026 for 64-bit Windows: 3.12,
# 3.13 and 3.14 have all of them; 3.15 has no onnxruntime). Install-Suite.ps1 Find-Python says the same.
NEWEST_PYTHON = (3, 14)


class PlanError(Exception):
    """A request that cannot be planned, in plain words."""


@dataclass
class Step:
    id: str
    kind: str                 # venv, deps, setup, task
    part: str                 # part id, or "" for Nova's own check task
    title: str
    argv: list = field(default_factory=list)
    cwd: str = ""
    task: str = ""            # Task Scheduler name (kind task)
    xml: str = ""             # the task definition (kind task)
    requirements: str = ""    # path of the requirements file (kind deps)
    option: str = ""          # the option's id (kind option); option_last: the step that finishes it
    option_last: bool = False

    def as_dict(self) -> dict:
        out = {"id": self.id, "kind": self.kind, "part": self.part, "title": self.title, "argv": self.argv,
               "cwd": self.cwd}
        if self.task:
            out["task"] = self.task
        return out


@dataclass
class Plan:
    steps: list
    selected: list
    skipped: list             # (part id, why)
    notes: list

    def as_dict(self) -> dict:
        return {"selected": self.selected, "skipped": [{"part": p, "why": w} for p, w in self.skipped],
                "notes": self.notes, "steps": [s.as_dict() for s in self.steps]}


def setup_id(part_id: str, argv) -> str:
    """A setup step's id comes from its words, not its place in the list: a step a later version adds or changes
    runs on the next update, and a step that only moved is not run again."""
    return f"setup:{part_id}:" + hashlib.sha256("\x00".join(argv).encode("utf-8")).hexdigest()[:12]


def resolve_argv(part: Part, argv, layout: Layout, platform: str) -> list:
    """"python" and "pythonw" in front mean the part's own venv; everything else is run as written."""
    first = argv[0].lower()
    if first.endswith(".exe"):
        first = first[:-4]
    if first in ("python", "pythonw"):
        exe = layout.venv_python(part.id, platform, windowless=(first == "pythonw"))
        return [str(exe)] + list(argv[1:])
    return list(argv)


def _order(parts: list) -> list:
    """Parts after the parts they need; otherwise in the order given."""
    done, out = set(), []
    by_id = {p.id: p for p in parts}

    def visit(p, trail=()):
        if p.id in done:
            return
        if p.id in trail:
            raise PlanError(f"{p.title} needs itself through {' -> '.join(trail)}")
        for n in p.needs:
            if n in by_id:
                visit(by_id[n], trail + (p.id,))
        done.add(p.id)
        out.append(p)

    for p in parts:
        visit(p)
    return out


def select(parts: list, platform: str, selected=None) -> tuple[list, list, list]:
    """(chosen parts in install order, skipped as (id, why), notes)."""
    by_id = {p.id: p for p in parts}
    if selected is None:
        wanted = [p.id for p in parts if p.default_on]
    else:
        wanted = list(dict.fromkeys(selected))
        for pid in wanted:
            if pid not in by_id:
                raise PlanError(f"There is no part called {pid!r}.")
    skipped, notes, chosen = [], [], []
    queue = list(wanted)
    seen = set()
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        p = by_id.get(pid)
        if p is None:
            continue
        if not p.runs_on(platform):
            why = f"{p.title} is skipped: it runs on {', '.join(p.platforms)} only, and this PC is {platform}."
            skipped.append((pid, why))
            continue
        chosen.append(p)
        for n in p.needs:
            if n not in seen and n not in wanted:
                notes.append(f"{p.title} needs {by_id[n].title}, so that one is installed too.")
            queue.append(n)
    # a part whose needed part was skipped cannot work
    names = {p.id for p in chosen}
    for p in list(chosen):
        gone = [n for n in p.needs if n not in names]
        if gone:
            chosen.remove(p)
            skipped.append((p.id, f"{p.title} is skipped: it needs {', '.join(gone)}, which cannot run on this PC."))
    return _order(chosen), skipped, notes


def suite_argv(python_exe: str, layout: Layout, *command) -> list:
    """A windowless "python -m suite" command for a task. --root goes BEFORE the command: argparse refuses it after."""
    exe = Path(python_exe)
    if exe.name.lower() == "python.exe":
        exe = exe.with_name("pythonw.exe")
    return [str(exe), "-E", "-s", "-m", "suite", "--root", str(layout.root), *command]


def option_steps(part: Part, option: dict, layout: Layout, platform: str, way: str = "add") -> list:
    """The commands that add (or remove) one option of a part, as steps run in the part's folder."""
    cmds = option[way]
    out = []
    for i, argv in enumerate(cmds):
        out.append(Step(f"option:{part.id}:{option['id']}:{way}{i + 1}", "option", part.id,
                        f"{part.title}: {option['label']} ({way} {i + 1} of {len(cmds)})",
                        resolve_argv(part, argv, layout, platform), str(part.folder), option=option["id"],
                        option_last=i == len(cmds) - 1))
    return out


RUNTIME_STEP = "runtime:vc"
VC_RUNTIME_PAGE = "https://aka.ms/vs/17/release/vc_redist.x64.exe"


def build_plan(parts: list, layout: Layout, platform: str, selected=None, friend: bool = False, user: str = "",
               python_exe: str = "python", trial: bool = False, skip_setup: bool = False, options=None) -> Plan:
    """trial: the tasks get "Suite Trial - " names and are registered switched off (they never run by themselves).
    skip_setup: leave out the parts' Python packages and setup steps (a test run that must not download packages or
    models; check 2026-12-04: the packages alone are several hundred MB for Jarvis).
    options: the add-ons the person ticked, as "part.option" ids (2026-12-10). None adds none: an update never adds
    or removes an option. Only an option of a chosen part counts, and only when this PC passes its show_if."""
    want_opts = {o for o in (options or ()) if isinstance(o, str)}
    chosen, skipped, notes = select(parts, platform, selected)
    if trial:
        notes.append("Trial install: its tasks are made switched off, no key is saved, and no app is started.")
    steps = []
    if platform == "windows" and not skip_setup and any(p.requirements for p in chosen):
        # Sandbox pass 2 (2026-12-10): a fresh Windows has no Microsoft Visual C++ runtime, so onnxruntime (Jarvis's wake
        # word and voice setup, Second Brain's meaning search) could not load. Checked first, installed only if missing.
        steps.append(Step(RUNTIME_STEP, "runtime", "", "Microsoft Visual C++ runtime (needed by the speech models)",
                          [], str(layout.root)))
    for p in chosen:
        folder = str(p.folder)
        steps.append(Step(f"venv:{p.id}", "venv", p.id, f"{p.title}: its own Python environment",
                          [python_exe, "-m", "venv", str(layout.venv(p.id))], folder))
        if p.requirements and not skip_setup:
            req = str(p.folder / p.requirements)
            steps.append(Step(f"deps:{p.id}", "deps", p.id, f"{p.title}: its Python packages",
                              [str(layout.venv_python(p.id, platform)), "-m", "pip", "install", "-r", req], folder,
                              requirements=req))
        for i, argv in enumerate(() if skip_setup else p.setup):
            steps.append(Step(setup_id(p.id, argv), "setup", p.id, f"{p.title}: setup step {i + 1}",
                              resolve_argv(p, argv, layout, platform), folder))
        for opt in p.options:
            if f"{p.id}.{opt['id']}" not in want_opts or skip_setup:
                continue
            steps += option_steps(p, opt, layout, platform, "add")
        if p.at_sign_in:
            if platform == "windows":
                if friend or p.source:
                    # Friend mode: the task asks Nova to start the part, so a cancelled or lapsed invite keeps it
                    # off at sign-in too (Nova's start refuses then). A part that names its repository goes the same
                    # way, so Nova can say that a newer release is here (notice.py). Any other part starts itself.
                    argv, cwd = suite_argv(python_exe, layout, "start", p.id), str(layout.root)
                else:
                    argv, cwd = resolve_argv(p, p.start, layout, platform), folder
                steps.append(Step(f"task:{p.id}", "task", p.id, f"{p.title}: start at sign-in", argv, cwd,
                                  task=tasks.task_name(p.id, p.task_name, trial),
                                  xml=tasks.sign_in_xml(user, argv, cwd, f"Starts {p.title} when you sign in.",
                                                        enabled=not trial)))
            else:
                notes.append(f"{p.title}: starting at sign-in is only set up on Windows for now.")
    if friend and platform == "windows":
        argv = suite_argv(python_exe, layout, "check", "--quiet")
        steps.append(Step("task:check", "task", "", "Suite: the hourly access check", argv, str(layout.root),
                          task=tasks.check_task(trial),
                          xml=tasks.hourly_xml(user, argv, str(layout.root), "Checks that Nova is still allowed.",
                                               enabled=not trial)))
    return Plan(steps, [p.id for p in chosen], skipped, notes)


def _tail(text: str, lines: int = 12) -> str:
    rows = [r for r in (text or "").splitlines() if r.strip()]
    return "\n".join("    " + r for r in rows[-lines:])


def _need_python(world: World, part: Part) -> str | None:
    have = world.python_version()
    want = tuple(int(x) for x in part.python.split("."))
    if tuple(have[:2]) < want:
        return (f"{part.title} needs Python {part.python} or newer, and this PC has "
                f"{have[0]}.{have[1]}. Install a newer Python and run the setup again.")
    return None


def _too_new_python(world: World, part: Part) -> str | None:
    """Only asked when a part's own environment has to be made: one that works already is left as it is."""
    have = tuple(world.python_version()[:2])
    if have <= NEWEST_PYTHON or not part.requirements:
        return None
    return (f"{part.title} cannot be set up with Python {have[0]}.{have[1]}: it is too new, and the parts "
            f"{part.title} needs are not out for it yet. Start the Nova installer again: it finds Python 3.12, 3.13 or 3.14, "
            "or offers to install 3.12 next to yours.")


def why_it_failed(text: str) -> str:
    """One plain line for the common reasons a download step stops on someone's own PC, or "". The tool's own last lines
    are still shown below it."""
    t = text or ""
    if "CERTIFICATE_VERIFY_FAILED" in t or "SSLEOFError" in t or "UNEXPECTED_EOF_WHILE_READING" in t:
        return ("This network gets in the way of secure downloads (some college, office and public Wi-Fi does). Use "
                "another network, such as a phone hotspot, and press Retry.")
    if "No space left on device" in t or "[WinError 112]" in t or "[Errno 28]" in t:
        return "The disk is full. Free some space and press Retry."
    if "ProxyError" in t or "407 Proxy" in t or "Tunnel connection failed" in t:
        return ("This network blocks the download (it goes through a proxy, as in many schools and offices). Use "
                "another network, such as a phone hotspot, and press Retry.")
    if any(f"[WinError {n}]" in t for n in (225, 226, 1260, 4551)):
        return ("An antivirus or a rule of this PC stopped one of the files. Look in the antivirus history, allow Nova, "
                "and press Retry.")
    if "[WinError 5]" in t or "[WinError 32]" in t or "[Errno 13]" in t:
        return ("Windows did not let one of the files be written. A running app or an antivirus may be holding it: close "
                "the app, wait a minute, and press Retry.")
    if "[WinError 206]" in t or "Long Path support" in t:
        return ("A file's name is too long for this PC. Ask someone who knows Windows to switch on long paths "
                "(LongPathsEnabled), restart the PC, and press Retry.")
    if any(w in t for w in ("ReadTimeoutError", "NewConnectionError", "ConnectTimeoutError", "ConnectionResetError",
                            "getaddrinfo failed", "IncompleteRead", "NameResolutionError", "RemoteDisconnected")):
        return "The internet connection was lost or too slow. What is downloaded is kept: press Retry."
    if "No matching distribution found" in t:
        return ("One of the downloads was not found. A network that blocks downloads gives the same words: try another "
                "network, such as a phone hotspot, and press Retry.")
    return ""


def _stopped(words: str, out: str) -> str:
    why = why_it_failed(out)
    return words + (" " + why if why else "") + "\n" + _tail(out)


def apply_plan(world: World, plan: Plan, layout: Layout, parts: list, say=print, force: bool = False,
               on_step=None) -> dict:
    """Carry out the steps. Returns {part id or "": "ok" or a plain reason it failed}. A failed part stops there; the
    other parts go on. Steps already done are skipped unless force. on_step(step, state, why): told "running", then
    "done" or "failed" (with the reason), or "skipped" when an earlier step of its part failed (the window's rows)."""
    tell = on_step or (lambda step, state, why="": None)
    state = State(layout)
    by_id = {p.id: p for p in parts}
    platform = world.platform()
    results: dict = {}
    failed: set = set()
    for step in plan.steps:
        if step.part in failed:
            tell(step, "skipped", "An earlier step of this app did not finish.")
            continue
        tell(step, "running", "")
        part = by_id.get(step.part)
        fail = None
        if part is not None and step.kind == "venv":
            fail = _need_python(world, part)
        if fail is None:
            try:
                fail = _run_step(world, step, part, layout, state, say, force, platform)
            except OSError as err:          # a full disk or a held file: this app stops with a reason, the others go on
                fail = _stopped(f"{step.title} did not finish.", f"{type(err).__name__}: {err}")
        if fail:
            say(f"  NOT DONE: {fail}")
            if step.kind != "runtime":          # the runtime is shared: its failure never skips the suite's own steps
                failed.add(step.part)
            results[step.part] = fail
            tell(step, "failed", fail)
        else:
            if step.kind != "runtime":          # the runtime is named in the results only when it failed
                results.setdefault(step.part, "ok")
            tell(step, "done", "")
    return results


def venv_looks_made(layout, part_id: str, platform: str) -> bool:
    """The files a finished venv has: its Python and pyvenv.cfg. Cheap: no process is started."""
    return layout.venv_python(part_id, platform).exists() and (layout.venv(part_id) / "pyvenv.cfg").is_file()


def venv_works(world, layout, part_id: str, platform: str) -> bool:
    """The venv's Python starts and has pip (`python -m venv` killed before ensurepip leaves one without)."""
    ran = world.run([str(layout.venv_python(part_id, platform)), "-c", "import pip"], timeout=60)
    return ran.code == 0


def _run_step(world, step, part, layout, state, say, force, platform):
    """None when done (or already done), else the reason in plain words."""
    entry = state.part(step.part) if step.part else {}
    if step.kind == "venv":
        there = venv_looks_made(layout, step.part, platform)
        if there and not force and venv_works(world, layout, step.part, platform):
            say(f"  {step.title}: already there.")
            return None
        too_new = _too_new_python(world, part) if part is not None else None
        if too_new:
            return too_new
        argv = list(step.argv)
        if there or layout.venv(step.part).exists():
            # a venv cut short (no pyvenv.cfg, or no working pip) is made again from scratch, and its packages with it
            say(f"  {step.title}: it is incomplete or broken, so it is made again...")
            argv.append("--clear")
        else:
            say(f"  {step.title}: creating it...")
        ran = world.run(argv, cwd=step.cwd)
        if ran.code != 0:
            return _stopped(f"{step.title} could not be made.", ran.out)
        state.set_part(step.part, venv=True, deps=None)
        return None
    if step.kind == "deps":
        try:
            digest = hashlib.sha256(Path(step.requirements).read_bytes()).hexdigest()
        except OSError:
            return f"{step.title}: the requirements file {step.requirements} is missing."
        if entry.get("deps") == digest and not force:
            say(f"  {step.title}: already installed.")
            return None
        say(f"  {step.title}: installing (a few minutes the first time)...")
        ran = world.run(step.argv, cwd=step.cwd)
        if ran.code != 0:
            return _stopped(f"{step.title} could not be installed.", ran.out)
        state.set_part(step.part, deps=digest)
        return None
    if step.kind == "setup":
        done = entry.get("setup_done") if isinstance(entry.get("setup_done"), list) else []
        if step.id in done and not force:
            say(f"  {step.title}: already done.")
            return None
        say(f"  {step.title}: running...")
        ran = world.run(step.argv, cwd=step.cwd)
        if ran.code != 0:
            return _stopped(f"{step.title} did not finish. What is done is kept; run the setup again.", ran.out)
        state.set_part(step.part, setup_done=done + [step.id])
        return None
    if step.kind == "task":
        # The task's definition is remembered by its checksum. An update registers only a task that changed: the
        # update runs without administrator rights, and Windows may refuse to overwrite a task an elevated install
        # made, so re-registering an unchanged task could only fail.
        digest = hashlib.sha256(step.xml.encode("utf-8")).hexdigest()
        had = entry.get("task") if step.part else state.read().get("check_task")
        exists = world.task_exists(step.task)       # True, False, or None when Windows could not say
        if had == digest and not force and exists is True:
            say(f"  {step.title}: already there.")
            return None
        if not had and exists is None:
            # fail closed: an unknown answer is never read as "no such task" (check 2026-12-04)
            return (f"{step.title}: Windows could not say whether a task called '{step.task}' already exists, so "
                    "nothing was registered. Run the installer again from a normal (not elevated) window, or check "
                    "Task Scheduler.")
        try:
            ours = bool(exists) and not had and tasks.made_for(world.task_xml(step.task), layout.root)
        except NotImplementedError:
            ours = False
        if not had and exists and not ours:
            # A task by this name that this install did not make belongs to someone else (on the owner's own PC, his
            # live "Sub-Agent 01 - ..." tasks have the agents' names): never overwrite it, and so never delete it later.
            return (f"{step.title}: a task called '{step.task}' already exists and Nova did not make it, so it "
                    "is left alone. Use a trial install (its tasks have their own names), or delete that task in Task "
                    "Scheduler if it is an old copy of Nova.")
        say(f"  {step.title}: registering the task...")
        if not world.task_register(step.task, step.xml):
            return f"{step.title}: Windows did not accept the task. Run the installer again with 'Run as administrator'."
        if step.part:
            state.set_part(step.part, task=digest, task_name=step.task)       # remove finds it by this name
        else:
            state.set_flag("check_task", digest)
            state.set_flag("check_task_name", step.task)
        return None
    if step.kind == "runtime":
        if world.vc_runtime_ok():
            say(f"  {step.title}: already there.")
            return None
        if state.read().get("trial") is True:
            return f"{step.title} is missing. A trial changes nothing outside its own folder, so it was not installed."
        say(f"  {step.title}: missing, so it is installed now (Windows may ask for permission)...")
        ok, words = world.install_vc_runtime()
        if ok and world.vc_runtime_ok():
            return None
        return (f"{step.title} could not be installed, so voice training and the wake word will not work. Install it "
                f"from {VC_RUNTIME_PAGE} and then press Retry.\n{_tail(words)}")
    if step.kind == "option":
        say(f"  {step.title}: running...")
        ran = world.run(step.argv, cwd=step.cwd)
        if ran.code != 0:
            return _stopped(f"{step.title} did not finish. What is done is kept; try again.", ran.out)
        if step.option_last:
            set_option(state, step.part, step.option, True)
        return None
    return f"unknown step {step.id}"


def set_option(state: State, part_id: str, option_id: str, on: bool) -> None:
    """Remember that one option of a part is on or off (install.json parts[<id>].options)."""
    got = state.part(part_id).get("options")
    got = dict(got) if isinstance(got, dict) else {}
    got[option_id] = bool(on)
    state.set_part(part_id, options=got)


def option_on(state: State, part_id: str, option_id: str) -> bool:
    got = state.part(part_id).get("options")
    return bool(isinstance(got, dict) and got.get(option_id))
