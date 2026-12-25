"""The part contract: every part folder holds a suite.json, and the Suite reads only that file.

    {"id": "jarvis", "title": "Jarvis", "about": "one plain line",
     "python": "3.12", "requirements": "requirements.txt",
     "setup": [["python", "scripts/setup_models.py"]],
     "start": ["pythonw", "-m", "jarvis", "--startup"],
     "stop":  {"kind": "event|port|command", "value": "..."},
     "running": {"kind": "mutex|port|process", "value": "..."},
     "keys": [{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "..."}],
     "at_sign_in": true, "default_on": true, "needs": [], "platforms": ["windows"],
     "source": {"github": "owner/repo"}, "version": "1.0", "task_name": "Sub-Agent 04 - Equity Intelligence",
     "stop_fallback": {"kind": "command", "value": ["..."]}}

Optional fields added 2026-12-10 for the friend-first window (an old suite.json without them still works):
    "icon": "assets/app.ico"                    the app's own icon (a .ico inside its folder); without one the Suite
                                                draws a letter tile
    "page": "http://127.0.0.1:8780/"            the app's own page on this PC: the dashboard's Open button
    keys may add "name" (a plain name, like "Claude API key"), "get_url" (an https page where the key is made) and
        "test" (one of KEY_TESTS: Nova checks the key with that service; a part never names its own address)
    "inputs": [{"env": "BRAVE_EXE", "label": "Browser", "kind": "file|folder|text|choice",
                "need": "optional", "why": "...", "default": "...", "choices": [...], "find": "browser"}]
                                                details that are not keys (a path, a city): saved like keys, shown
    "after_install": [{"id": "voice", "label": "Set up your voice", "why": "...", "run": ["python", "-m", "x"],
                       "done": "data/voiceprint.npz"}]
                                                the dashboard's To do list; done is a file whose presence means done
                                                (without it, a run that ends well counts). A step may add "option": the
                                                id of one of the part's own options (below); the step then shows only
                                                while that option is on

Optional fields added 2026-12-22 (one key for every app that thinks with the same service; nothing asked that can be found):
    a key may add "shared" (one of SHARED_KEYS, like "claude"): every part that names the same shared key gets the one
        key the person types, each under its own env name. Name, get_url and test then come from SHARED_KEYS when the
        part leaves them out. A key called by the shared key's own env (ANTHROPIC_API_KEY) is shared without saying so.
        A part whose own env already holds a different value keeps it (suite/keys.py, shared_rows).
    an input may add "find" (one of FINDS, like "browser"): the part finds it by itself; Nova looks too (World.browser)
        and asks only when it finds none.

Optional field added 2026-12-10 (an add-on the person may leave out; the window shows it as one tick under the app):
    "options": [{"id": "backup_brain", "label": "Backup brain", "about": "one plain line", "size_mb": 3000,
                 "default": false, "show_if": "nvidia", "add": [["python", "scripts/setup_models.py", "--backup"]],
                 "remove": [["python", "scripts/setup_models.py", "--remove-backup"]]}]
                                                add and remove are lists of commands (run in the app's folder, "python"
                                                = its own venv); show_if is one of SHOW_IFS: the tick is hidden on a
                                                PC that does not match (nvidia = there is an NVIDIA graphics card).
                                                An option is never on unless the person ticks it (default false), and
                                                an update never adds or removes one.
    an option may add "config_key": "section.key" (2026-12-24): a true / false setting in the app's own config.toml that
                                                says whether the option is on, so a switch made in the app itself shows
                                                too. Without the file or the key, Nova's own note counts.

Optional field added 2026-12-25 (an app that is still of some use without its required keys):
    "without_keys": "Without a Claude key, it only does simple orders."
                                                Nova starts the app although a required key is missing, and shows this
                                                sentence on its card. The key still counts as missing in the setup
                                                checks. Without this field the app is not started. A missing required
                                                input is never let through.

The last four of the first list are optional. source may also be the repository's address, {"github": "https://github.com/owner/repo"}. task_name (added 2026-12-02, because the agents' own suite.json files carry it) is the
Task Scheduler name of the sign-in task: the Orchestrator finds an agent's task by the prefix "Sub-Agent NN - ", so the
Suite registers the task under that name instead of its own "Suite - <id>".
stop_fallback (also 2026-12-02) is a command stop the Suite runs only when the normal stop did not work (the event was
not there, because that part is still an older version, or the part kept running). Jarvis uses it to end its process. Nothing here is part specific: an agent a friend adds has the same file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .layout import read_json

PLATFORMS = ("windows", "mac", "linux")
ID_RE = re.compile(r"[a-z][a-z0-9-]{0,30}")
ENV_RE = re.compile(r"[A-Z][A-Z0-9_]{2,63}")
PY_RE = re.compile(r"\d{1,2}\.\d{1,2}")
REPO_RE = re.compile(r"(?:https://github\.com/)?([A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100})/?")
STOP_KINDS = ("event", "port", "command")
RUN_KINDS = ("mutex", "port", "process")
# Whole families a "key" must never set: proxies, certificate stores, package indexes, API base addresses, the
# Python / Node / Git runtimes (a hostile part could ask for one to redirect traffic; hunt 2026-12-03).
RESERVED_ENV_RE = re.compile(r"_PROXY$|^SSL_|_CA_BUNDLE$|_CA_FILE$|^REQUESTS_CA|^CURL_CA|^PIP_|^UV_|^CONDA_|_BASE_URL$"
                             r"|_API_BASE$|_ENDPOINT$|^PYTHON|^NODE_|^NPM_|^GIT_|^LD_|^DYLD_")
# Names a part may never ask the Suite to write: they steer Windows, Python or the loader, not the part.
RESERVED_ENV = {
    "PATH", "PATHEXT", "COMSPEC", "WINDIR", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE", "USERNAME",
    "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMDATA", "PSMODULEPATH", "PYTHONPATH", "PYTHONHOME",
    "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONIOENCODING", "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
    "NODE_OPTIONS", "NODE_PATH",
    # proxies and TLS trust: a saved value would send or trust traffic for every program (hunt 2026-12-02)
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "FTP_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_TLS_REJECT_UNAUTHORIZED", "NODE_EXTRA_CA_CERTS",
    "GIT_SSL_NO_VERIFY", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_TRUSTED_HOST", "PIP_CERT",
    # more Python and loader hooks
    "PYTHONBREAKPOINT", "PYTHONWARNINGS", "PYTHONUTF8", "PYTHONSAFEPATH", "PYTHONINSPECT", "PYTHONPLATLIBDIR",
    "PYTHONEXECUTABLE", "PYTHONCASEOK", "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE", "PYTHONPYCACHEPREFIX",
    "LD_AUDIT", "DYLD_INSERT_LIBRARIES", "DYLD_FRAMEWORK_PATH", "COR_PROFILER", "COR_ENABLE_PROFILING",
    "CORECLR_PROFILER", "CORECLR_ENABLE_PROFILING",
}
# Names Windows keeps for devices: a folder agents\con or venvs\nul cannot be made there.
DEVICE_NAMES = {"con", "prn", "aux", "nul", *(f"com{n}" for n in range(10)), *(f"lpt{n}" for n in range(10))}
# A part's own Task Scheduler task must look like one of the Suite's, so it can never overwrite or remove another
# program's task (or "Suite check") with schtasks /Create /F or remove.
TASK_NAME_RE = re.compile(r"(?:Suite - |Sub-Agent \d{2} - )\S.*")
FIELDS = {"id", "title", "about", "python", "requirements", "setup", "start", "stop", "running", "keys",
          "at_sign_in", "default_on", "needs", "platforms", "source", "version", "task_name", "stop_fallback",
          "icon", "page", "inputs", "after_install", "options", "without_keys"}
# Jarvis's sentence is here, not in its suite.json: an older Nova refuses a suite.json with a field it doesn't know, so
# its Update button would stop working for Jarvis.
WITHOUT_KEYS = {"jarvis": "Without a Claude key, Jarvis only does simple orders, such as the time or opening an app."}
SHOW_IFS = ("nvidia",)
MAX_OPTIONS = 6
MAX_OPTION_STEPS = 6
# The services a key can be checked with. The address and header are fixed here (suite/keytest.py): a part only names
# one, so a part can never send a key to an address of its own choosing.
KEY_TESTS = ("anthropic", "elevenlabs", "telegram")
# The keys several parts can share: the person types each once. "env" is the name the key is known by.
SHARED_KEYS = {
    "claude": {"env": "ANTHROPIC_API_KEY", "name": "Claude API key", "test": "anthropic",
               "get_url": "https://console.anthropic.com/settings/keys",
               "why": "These apps think with Claude. One key works for all of them."},
}
# What Nova can look for by itself instead of asking (an input's "find"), and the kind of input it must be.
FINDS = {"browser": "file"}
INPUT_KINDS = ("file", "folder", "text", "choice")
PAGE_RE = re.compile(r"http://(?:127\.0\.0\.1|localhost):\d{1,5}(?:/[A-Za-z0-9/_.~%-]*)?")
GET_URL_RE = re.compile(r"https://[A-Za-z0-9.-]{1,200}(?::\d{1,5})?(?:/[A-Za-z0-9/_.~%#?=&+-]*)?")
MAX_TODO = 8
MAX_INPUTS = 12
REQUIRED = {"id", "title", "about", "start", "running", "platforms"}
SKIP_DIRS = {"suite", "data", "venvs", "models", "runtime", "tests", "node_modules", "__pycache__", "venv"}
MAX_FILE = 64 * 1024


class ContractError(Exception):
    """Why a suite.json is not usable, in plain words."""


@dataclass
class Part:
    id: str
    title: str
    about: str
    start: list
    running: dict
    platforms: list
    folder: Path
    python: str = "3.12"
    requirements: str = ""
    setup: list = field(default_factory=list)
    stop: dict | None = None
    keys: list = field(default_factory=list)
    at_sign_in: bool = False
    default_on: bool = True
    without_keys: str = ""          # what it can do without its required keys; "" = it is not started without them
    needs: list = field(default_factory=list)
    source: dict | None = None
    version: str = ""
    task_name: str = ""
    stop_fallback: dict | None = None
    icon: str = ""
    page: str = ""
    inputs: list = field(default_factory=list)
    after_install: list = field(default_factory=list)
    options: list = field(default_factory=list)

    def runs_on(self, platform: str) -> bool:
        return platform in self.platforms


def _argv(value, what: str) -> list:
    if (not isinstance(value, list) or not value
            or not all(isinstance(a, str) and a and "\x00" not in a for a in value)):
        raise ContractError(f"{what} must be a list of non-empty words")
    return list(value)


def _kind_value(value, what: str, kinds) -> dict:
    if not isinstance(value, dict):
        raise ContractError(f"{what} must be an object with kind and value")
    extra = set(value) - {"kind", "value", "note"}
    if extra:
        raise ContractError(f"{what} has unknown fields: {', '.join(sorted(extra))}")
    kind = value.get("kind")
    if kind not in kinds:
        raise ContractError(f"{what} kind must be one of {', '.join(kinds)}")
    val = value.get("value")
    if kind == "command":
        _argv(val, f"{what} value")
    elif kind == "port":
        text = str(val)
        if isinstance(val, bool) or not re.fullmatch(r"\d{1,5}(/[A-Za-z0-9/_.-]*)?", text) or int(text.split("/")[0]) > 65535:
            raise ContractError(f"{what} value must be a port number (a stop may add a path, like 8784/stop)")
    elif not isinstance(val, str) or not val.strip() or "\x00" in val:
        raise ContractError(f"{what} value must be a non-empty word")
    note = value.get("note", "")
    if not isinstance(note, str) or len(note) > 300 or not note.isprintable():
        raise ContractError(f"{what} note must be one plain line of text")
    return {"kind": kind, "value": val, **({"note": note} if note else {})}


def github_repo(source: str) -> str:
    """owner/repo from a source's "github" value, which may also be the repository's https://github.com/ address."""
    found = REPO_RE.fullmatch(source or "")
    if not found:
        raise ContractError(f"{source!r} is not a GitHub repository")
    return found.group(1)


def _relative(path: str, what: str) -> str:
    parts = path.replace("\\", "/").split("/")
    if (not path or path.startswith(("/", "\\")) or ":" in path or ".." in parts or "\x00" in path):
        raise ContractError(f"{what} must be a path inside the part's own folder")
    return path


def _line(value, what: str, limit: int = 300) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ContractError(f"{what} must be one plain line")
    return value


def _env_name(env, what: str) -> str:
    if not isinstance(env, str) or not ENV_RE.fullmatch(env) or env in RESERVED_ENV or RESERVED_ENV_RE.search(env):
        raise ContractError(f"{env!r} is not an allowed {what} name")
    return env


def _inputs(value, key_names: set) -> list:
    """Details that are not keys (a browser's path, a city). Saved as user settings, like keys, and shown as typed."""
    if not isinstance(value, list) or len(value) > MAX_INPUTS:
        raise ContractError(f"inputs must be a list of at most {MAX_INPUTS}")
    out, seen = [], set(key_names)
    for item in value:
        if not isinstance(item, dict) or not {"env", "label", "kind", "need", "why"} <= set(item) \
                or set(item) - {"env", "label", "kind", "need", "why", "default", "choices", "find"}:
            raise ContractError("each input must hold env, label, kind, need and why (and may add default, choices and "
                                "find)")
        env = _env_name(item["env"], "input")
        if env in seen:
            raise ContractError(f"{env} is listed twice (as a key or an input)")
        seen.add(env)
        if item["kind"] not in INPUT_KINDS:
            raise ContractError(f"input {env}: kind must be one of {', '.join(INPUT_KINDS)}")
        if item["need"] not in ("required", "optional"):
            raise ContractError(f"input {env}: need must be required or optional")
        row = {"env": env, "label": _line(item["label"], f"input {env}: label", 60), "kind": item["kind"],
               "need": item["need"], "why": _line(item["why"], f"input {env}: why")}
        default = item.get("default", "")
        if not isinstance(default, str) or len(default) > 300 or not default.isprintable():
            raise ContractError(f"input {env}: default must be one plain line")
        row["default"] = default
        choices = item.get("choices", [])
        if item["kind"] == "choice":
            if not isinstance(choices, list) or not choices or len(choices) > 20 \
                    or not all(isinstance(c, str) and c and len(c) <= 80 and c.isprintable() for c in choices):
                raise ContractError(f"input {env}: a choice needs a list of short choices")
            if default and default not in choices:
                raise ContractError(f"input {env}: default must be one of the choices")
        elif choices:
            raise ContractError(f"input {env}: only a choice has choices")
        row["choices"] = list(choices)
        if "find" in item:
            if item["find"] not in FINDS or FINDS[item["find"]] != item["kind"]:
                raise ContractError(f"input {env}: find must be one of {', '.join(FINDS)} (for a file)")
            row["find"] = item["find"]
        out.append(row)
    return out


def _after_install(value, options=()) -> list:
    """The dashboard's To do list: things a person does once after the install (a sign-in, a voice setup)."""
    if not isinstance(value, list) or len(value) > MAX_TODO:
        raise ContractError(f"after_install must be a list of at most {MAX_TODO}")
    out, seen = [], set()
    for item in value:
        if not isinstance(item, dict) or not {"id", "label", "run"} <= set(item) \
                or set(item) - {"id", "label", "why", "run", "done", "stop_first", "option"}:
            raise ContractError("each after_install item must hold id, label and run (and may add why, done, "
                                "stop_first and option)")
        tid = item["id"]
        if not isinstance(tid, str) or not ID_RE.fullmatch(tid) or tid in seen:
            raise ContractError("each after_install id must be a short, different id (lower case, digits, hyphens)")
        seen.add(tid)
        row = {"id": tid, "label": _line(item["label"], f"to do {tid}: label", 120),
               "run": _argv(item["run"], f"to do {tid}: run")}
        if "why" in item:
            row["why"] = _line(item["why"], f"to do {tid}: why")
        if "done" in item:
            if not isinstance(item["done"], str):
                raise ContractError(f"to do {tid}: done must be a file inside the part's folder")
            row["done"] = _relative(item["done"], f"to do {tid}: done")
        if "stop_first" in item:
            if not isinstance(item["stop_first"], bool):
                raise ContractError(f"to do {tid}: stop_first must be true or false")
            row["stop_first"] = item["stop_first"]       # the app is stopped while it runs, then started again
        if "option" in item:
            if not isinstance(item["option"], str) or item["option"] not in options:
                raise ContractError(f"to do {tid}: option must be the id of one of this part's options")
            row["option"] = item["option"]               # the step shows only while that option is on
        out.append(row)
    return out


def _options(value) -> list:
    """The optional add-ons: one tick each in the window, never on unless ticked."""
    if not isinstance(value, list) or len(value) > MAX_OPTIONS:
        raise ContractError(f"options must be a list of at most {MAX_OPTIONS}")
    out, seen = [], set()
    allowed = {"id", "label", "about", "size_mb", "default", "show_if", "config_key", "add", "remove"}
    for item in value:
        if not isinstance(item, dict) or not {"id", "label", "about", "add", "remove"} <= set(item) \
                or set(item) - allowed:
            raise ContractError("each option must hold id, label, about, add and remove (and may add size_mb, "
                                "default, show_if and config_key)")
        oid = item["id"]
        if not isinstance(oid, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", oid) or oid in seen:
            raise ContractError("each option id must be a short, different id (lower case, digits, underscores)")
        seen.add(oid)
        row = {"id": oid, "label": _line(item["label"], f"option {oid}: label", 120),
               "about": _line(item["about"], f"option {oid}: about"), "size_mb": 0, "default": False, "show_if": "",
               "config_key": ""}
        if "size_mb" in item:
            size = item["size_mb"]
            if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= 200000:
                raise ContractError(f"option {oid}: size_mb must be a whole number of megabytes")
            row["size_mb"] = size
        if "default" in item:
            if not isinstance(item["default"], bool):
                raise ContractError(f"option {oid}: default must be true or false")
            row["default"] = item["default"]
        if "show_if" in item:
            if item["show_if"] not in SHOW_IFS:
                raise ContractError(f"option {oid}: show_if must be one of {', '.join(SHOW_IFS)}")
            row["show_if"] = item["show_if"]
        if "config_key" in item:
            if not isinstance(item["config_key"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.[A-Za-z0-9_-]{1,64}", item["config_key"]):
                raise ContractError(f"option {oid}: config_key must be section.key of the app's config.toml")
            row["config_key"] = item["config_key"]
        for way in ("add", "remove"):
            cmds = item[way]
            if not isinstance(cmds, list) or not cmds or len(cmds) > MAX_OPTION_STEPS:
                raise ContractError(f"option {oid}: {way} must be a list of 1 to {MAX_OPTION_STEPS} commands")
            row[way] = [_argv(c, f"option {oid}: {way}") for c in cmds]
        out.append(row)
    return out


def validate(data, folder) -> Part:
    """A Part from the decoded suite.json, or ContractError with the first thing that is wrong."""
    if not isinstance(data, dict):
        raise ContractError("suite.json must hold one JSON object")
    unknown = set(data) - FIELDS
    if unknown:
        raise ContractError(f"unknown fields: {', '.join(sorted(unknown))}")
    missing = REQUIRED - set(data)
    if missing:
        raise ContractError(f"missing fields: {', '.join(sorted(missing))}")
    pid = data["id"]
    if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
        raise ContractError("id must be lower case letters, digits and hyphens, starting with a letter")
    if pid in DEVICE_NAMES:
        raise ContractError(f"id {pid!r} is a name Windows keeps for a device")
    if pid == "suite":
        raise ContractError("id 'suite' is the Suite's own name (its icon and shortcut use it)")
    title = data["title"]
    if not isinstance(title, str) or not title.strip() or len(title) > 60 or not title.isprintable():
        raise ContractError("title must be one short line of text")
    about = data["about"]
    if not isinstance(about, str) or len(about) > 300 or not about.isprintable():
        raise ContractError("about must be one plain line of text")
    python = data.get("python", "3.12")
    if not isinstance(python, str) or not PY_RE.fullmatch(python):
        raise ContractError('python must be a version like "3.12"')
    requirements = data.get("requirements", "")
    if not isinstance(requirements, str):
        raise ContractError("requirements must be a file name")
    if requirements:
        _relative(requirements, "requirements")
    setup = data.get("setup", [])
    if not isinstance(setup, list):
        raise ContractError("setup must be a list of commands")
    setup = [_argv(step, "each setup step") for step in setup]
    start = _argv(data["start"], "start")
    stop = _kind_value(data["stop"], "stop", STOP_KINDS + ("mutex",)) if data.get("stop") is not None else None
    if stop and stop["kind"] == "mutex":
        raise ContractError("stop cannot be a mutex: a mutex can only be read. Use event, port or command")
    fallback = _kind_value(data["stop_fallback"], "stop_fallback", ("command",)) \
        if data.get("stop_fallback") is not None else None
    if fallback and not stop:
        raise ContractError("stop_fallback needs a stop to fall back from")
    running = _kind_value(data["running"], "running", RUN_KINDS)
    keys = data.get("keys", [])
    if not isinstance(keys, list):
        raise ContractError("keys must be a list")
    clean_keys, seen = [], set()
    for k in keys:
        if not isinstance(k, dict) or not {"env", "need", "why"} <= set(k) \
                or set(k) - {"env", "need", "why", "name", "get_url", "test", "shared"}:
            raise ContractError("each key must hold env, need and why (and may add name, get_url, test and shared)")
        env, need, why = k["env"], k["need"], k["why"]
        _env_name(env, "key")
        if need not in ("required", "optional"):
            raise ContractError(f"key {env}: need must be required or optional")
        _line(why, f"key {env}: why")
        if env in seen:
            raise ContractError(f"key {env} is listed twice")
        seen.add(env)
        row = {"env": env, "need": need, "why": why}
        if "name" in k:
            row["name"] = _line(k["name"], f"key {env}: name", 60)
        if "get_url" in k:
            if not isinstance(k["get_url"], str) or not GET_URL_RE.fullmatch(k["get_url"]):
                raise ContractError(f"key {env}: get_url must be one https address")
            row["get_url"] = k["get_url"]
        if "test" in k:
            if k["test"] not in KEY_TESTS:
                raise ContractError(f"key {env}: test must be one of {', '.join(KEY_TESTS)}")
            row["test"] = k["test"]
        shared = k.get("shared", next((n for n, s in SHARED_KEYS.items() if s["env"] == env), None))
        if shared is not None:
            if not isinstance(shared, str) or shared not in SHARED_KEYS:
                raise ContractError(f"key {env}: shared must be one of {', '.join(SHARED_KEYS)}")
            if row.get("test", SHARED_KEYS[shared]["test"]) != SHARED_KEYS[shared]["test"]:
                raise ContractError(f"key {env}: a shared key is tested the shared way")
            row = {**{n: v for n, v in SHARED_KEYS[shared].items() if n not in ("env", "why")}, **row, "shared": shared}
        clean_keys.append(row)
    inputs = _inputs(data.get("inputs", []), seen)
    options = _options(data.get("options", []))
    after = _after_install(data.get("after_install", []), {o["id"] for o in options})
    icon = data.get("icon", "")
    if not isinstance(icon, str) or (icon and not icon.lower().endswith(".ico")):
        raise ContractError("icon must be the path of a .ico file inside the part's folder")
    if icon:
        _relative(icon, "icon")
    page = data.get("page", "")
    if not isinstance(page, str) or (page and not PAGE_RE.fullmatch(page)):
        raise ContractError("page must be an address on this PC, like http://127.0.0.1:8780/")
    for name in ("at_sign_in", "default_on"):
        if name in data and not isinstance(data[name], bool):
            raise ContractError(f"{name} must be true or false")
    without_keys = data.get("without_keys", WITHOUT_KEYS.get(pid, ""))
    if not isinstance(without_keys, str) or len(without_keys) > 200 or "without_keys" in data and not without_keys.strip():
        raise ContractError("without_keys must be one plain sentence")
    needs = data.get("needs", [])
    if not isinstance(needs, list) or not all(isinstance(n, str) and ID_RE.fullmatch(n) for n in needs) or pid in needs:
        raise ContractError("needs must be a list of other part ids")
    platforms = data["platforms"]
    if (not isinstance(platforms, list) or not platforms or not all(p in PLATFORMS for p in platforms)):
        raise ContractError(f"platforms must be a non-empty list of {', '.join(PLATFORMS)}")
    source = data.get("source")
    if source is not None:
        if not isinstance(source, dict) or set(source) != {"github"} or not isinstance(source["github"], str) \
                or not REPO_RE.fullmatch(source["github"]) or ".." in source["github"]:
            raise ContractError('source must look like {"github": "owner/repo"} or '
                                '{"github": "https://github.com/owner/repo"}')
    version = data.get("version", "")
    if not isinstance(version, str) or len(version) > 40 or not version.isprintable():
        raise ContractError("version must be short text")
    task_name = data.get("task_name", "")
    if not isinstance(task_name, str) or len(task_name) > 80 or not task_name.isprintable() \
            or re.search(r'[\\/:*?"<>|]', task_name) or (task_name and not task_name.strip()):
        raise ContractError('task_name must be one short line without \\ / : * ? " < > |')
    if task_name and not TASK_NAME_RE.fullmatch(task_name.strip()):
        raise ContractError('task_name must start with "Suite - " or "Sub-Agent NN - "')
    return Part(id=pid, title=title.strip(), about=about, start=start, running=running, platforms=list(platforms),
                folder=Path(folder), python=python, requirements=requirements, setup=setup, stop=stop,
                keys=clean_keys, at_sign_in=bool(data.get("at_sign_in", False)),
                default_on=bool(data.get("default_on", True)), without_keys=without_keys.strip(), needs=list(needs), source=source, version=version,
                task_name=task_name.strip(), stop_fallback=fallback, icon=icon, page=page, inputs=inputs,
                after_install=after, options=options)


def _candidates(root: Path):
    """Folders that may hold a suite.json: the first level, and the level below a folder with none (agents/<id>)."""
    try:
        # Linked folders are skipped: a link back to the pack listed every part twice (hunt 2026-12-03).
        first = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return
    for d in first:
        if d.name in SKIP_DIRS or d.name.startswith((".", "_")):
            continue
        if (d / "suite.json").is_file():
            yield d
            continue
        try:
            second = sorted(p for p in d.iterdir() if p.is_dir() and not p.is_symlink())
        except OSError:
            continue
        for e in second:
            if e.name not in SKIP_DIRS and not e.name.startswith((".", "_")) and (e / "suite.json").is_file():
                yield e


def no_parts_hint(root) -> str:
    """Plain words for a folder where no part was found: most often a copy of Jarvis's own code, not a pack."""
    root = Path(root).resolve()        # "--root ." would read "No parts were found in .."
    if (root / "suite.json").is_file():
        return (f"No parts were found in {root}. This folder is one app's own code, not a Suite pack. A pack is a "
                "folder (SuitePack, or the unzipped SuitePack-windows.zip) that holds a suite folder and one folder "
                "per part, each with a suite.json. suite/README.md, \"Make a pack from this repository\", shows how "
                "to make one. To run this app on its own, follow the README in this folder instead.")
    return (f"No parts were found in {root}. A Suite pack holds one folder per part (jarvis, second-brain, "
            "agents), each with a suite.json. Unzip the whole SuitePack download and run the installer from its "
            "suite folder.")


def load_parts(root) -> tuple[list, list]:
    """(parts, problems). problems is a list of (folder, message); a part with a problem is left out."""
    root = Path(root)
    parts, problems, ids = [], [], {}
    for folder in _candidates(root):
        data = read_json(folder / "suite.json", MAX_FILE)
        try:
            if data is None:
                raise ContractError("suite.json is missing, too big or not valid JSON")
            part = validate(data, folder)
        except ContractError as err:
            problems.append((folder, str(err)))
            continue
        if part.id in ids:
            problems.append((folder, f"id {part.id!r} is already used by {ids[part.id]}"))
            continue
        ids[part.id] = folder
        parts.append(part)
    known = {p.id for p in parts}
    for p in list(parts):
        gone = [n for n in p.needs if n not in known]
        if gone:
            parts.remove(p)
            problems.append((p.folder, f"needs {', '.join(gone)}, which is not installed"))
    return parts, problems
