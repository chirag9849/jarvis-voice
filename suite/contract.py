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

The last four are optional. source may also be the repository's address, {"github": "https://github.com/owner/repo"}. task_name (added 2026-12-02, because the agents' own suite.json files carry it) is the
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
          "at_sign_in", "default_on", "needs", "platforms", "source", "version", "task_name", "stop_fallback"}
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
    needs: list = field(default_factory=list)
    source: dict | None = None
    version: str = ""
    task_name: str = ""
    stop_fallback: dict | None = None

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
        if not isinstance(k, dict) or set(k) != {"env", "need", "why"}:
            raise ContractError("each key must hold exactly env, need and why")
        env, need, why = k["env"], k["need"], k["why"]
        if not isinstance(env, str) or not ENV_RE.fullmatch(env) or env in RESERVED_ENV \
                or RESERVED_ENV_RE.search(env):
            raise ContractError(f"{env!r} is not an allowed key name")
        if need not in ("required", "optional"):
            raise ContractError(f"key {env}: need must be required or optional")
        if not isinstance(why, str) or not why.strip() or len(why) > 300 or not why.isprintable():
            raise ContractError(f"key {env}: why must be one plain line")
        if env in seen:
            raise ContractError(f"key {env} is listed twice")
        seen.add(env)
        clean_keys.append({"env": env, "need": need, "why": why})
    for name in ("at_sign_in", "default_on"):
        if name in data and not isinstance(data[name], bool):
            raise ContractError(f"{name} must be true or false")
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
                default_on=bool(data.get("default_on", True)), needs=list(needs), source=source, version=version,
                task_name=task_name.strip(), stop_fallback=fallback)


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
