"""Add an agent: `python -m suite add-agent <id> "<title>"`, and the app's button.

The pack lays the agents out as `agents/` (the sub-agents public copy): `agents/_template/`, `agents/_shared/` and one
folder per agent. Two ways to make an agent, in this order:

1. **The agents' own tool** (the normal way). When the install has `agents/_shared/suitekit`, this runs
   `python -m suitekit add <id> "<title>" --root agents` with an agents-part venv's Python (the Orchestrator's, else
   any part under `agents/` that has one, else the Python that runs the Suite), and `agents/_shared` as the working
   folder, which is what puts `suitekit` on the import path (the Suite's World passes no environment, and `python -m`
   needs none). suitekit numbers the agent (5 to 9), fills `{{id}} {{title}} {{about}} {{num}} {{num2}} {{port}}`,
   writes its line into `_shared/ledger/extra_agents.json` (that is the whole registration: the Orchestrator, the
   publisher and the site read it) and checks the new suite.json. The Suite then checks that file against its own
   contract too, and undoes everything if it does not fit.
2. **A copy only** (an install without suitekit, an older pack). Copies `agents/_template` to `agents/<id>`, fills the
   same `{{...}}` placeholders (a number and port that no part uses) and checks the contract. The agent is NOT
   registered with the Orchestrator then; the words say so.

Either way `python -m suite add-agent` then adds the agent to install.json's selected parts, so the Suite window
lists it and stop, start, remove and the kill switch cover it.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from .contract import DEVICE_NAMES, ID_RE, ContractError, load_parts, validate
from .layout import Layout, read_json

TEXT = {".py", ".json", ".md", ".txt", ".toml", ".cmd", ".ps1", ".bat", ".js", ".html", ".yml", ".yaml", ".cfg", ".ini"}
RESERVED = {"suite", "data", "venvs", "models", "runtime", "tests", "venv", "node_modules"}
PLACEHOLDER = re.compile(r"\{\{[a-z0-9]+\}\}")
FIRST_NUMBER, LAST_NUMBER = 5, 9           # the agents' own numbering (suitekit): 1-4 and 0 are the shipped ones
BASE_PORT = 8780
EXTRA_FILE = Path("_shared") / "ledger" / "extra_agents.json"
SUITEKIT_TIMEOUT = 120


class AddAgentError(Exception):
    """Why no agent was made, in plain words."""


# The title and about go into agent.py, agent.toml and other files as they are (only JSON is escaped), so a quote,
# backslash or brace could end a string and become code, or break the file (hunt 2026-12-02).
UNSAFE_TEXT = re.compile(r'["\\{}`$]')


def check_names(layout: Layout, agent_id: str, title: str, about: str = "") -> None:
    if not isinstance(agent_id, str) or not ID_RE.fullmatch(agent_id) or agent_id in RESERVED:
        raise AddAgentError("The id must be lower case letters, digits and hyphens, starting with a letter "
                            "(for example: weather-watcher).")
    if agent_id in DEVICE_NAMES:
        raise AddAgentError(f"Windows keeps the name {agent_id} for a device, so it cannot be a folder. Pick another id.")
    if not isinstance(title, str) or not title.strip() or len(title) > 60 or not title.isprintable():
        raise AddAgentError("The title must be one short line of text (60 characters at most).")
    if UNSAFE_TEXT.search(title):
        raise AddAgentError('The title cannot hold " \\ { } ` or $. Use letters, digits, spaces and plain punctuation.')
    if not isinstance(about, str) or len(about) > 300 or not about.isprintable():
        raise AddAgentError("The description must be one line of text (300 characters at most).")
    if UNSAFE_TEXT.search(about):
        raise AddAgentError('The description cannot hold " \\ { } ` or $.')
    parts, _ = load_parts(layout.root)
    if any(p.id == agent_id for p in parts):
        raise AddAgentError(f"There is already a part called {agent_id}. Pick another id.")


def agents_dir(layout: Layout) -> Path:
    return layout.root / "agents"


def has_suitekit(layout: Layout) -> bool:
    return (agents_dir(layout) / "_shared" / "suitekit" / "__main__.py").is_file()


def agents_python(layout: Layout, world, parts=None) -> str:
    """The Python to run suitekit with: an agents-part venv's, else the one that runs the Suite."""
    platform = world.platform() if world is not None else "windows"
    if parts is None:
        parts, _ = load_parts(layout.root)
    base = agents_dir(layout).resolve()
    mine = []
    for p in parts:
        try:
            Path(p.folder).resolve().relative_to(base)
        except (ValueError, OSError):
            continue
        mine.append(p)
    mine.sort(key=lambda p: (p.id != "orchestrator", p.id))
    for p in mine:
        exe = layout.venv_python(p.id, platform)
        if exe.exists():
            return str(exe)
    return world.python_exe() if world is not None else "python"


def _extra_bytes(layout: Layout):
    f = agents_dir(layout) / EXTRA_FILE
    try:
        return f.read_bytes()
    except OSError:
        return None


def _restore_extra(layout: Layout, before) -> None:
    f = agents_dir(layout) / EXTRA_FILE
    if before is None:
        f.unlink(missing_ok=True)
    else:
        f.write_bytes(before)


def _json_line(text: str):
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None


def _via_suitekit(layout: Layout, world, agent_id: str, title: str, about: str, when: str, say) -> Path:
    agents = agents_dir(layout)
    argv = [agents_python(layout, world), "-m", "suitekit", "add", agent_id, title, "--root", str(agents)]
    if about:
        argv += ["--about", about]
    if when:
        argv += ["--when", when]
    dest = agents / agent_id
    before = _extra_bytes(layout)
    ran = world.run(argv, cwd=str(agents / "_shared"), timeout=SUITEKIT_TIMEOUT)
    info = _json_line(ran.out) if ran.code == 0 else None
    if info is None:
        words = (ran.out or "").strip().splitlines()
        last = words[-1] if words else ""
        if last.startswith("Not added:"):
            raise AddAgentError(last[len("Not added:"):].strip())
        raise AddAgentError("The agents' own tool (suitekit) did not make the agent."
                            + (f" It said: {last[:200]}" if last else ""))
    data = read_json(dest / "suite.json")
    try:
        if not isinstance(data, dict):
            raise ContractError("suite.json is missing or not valid JSON")
        validate(data, dest)
    except ContractError as err:
        shutil.rmtree(dest, ignore_errors=True)         # undo what suitekit did: the folder and its registry line
        _restore_extra(layout, before)
        raise AddAgentError(f"The new agent's suite.json does not fit the part contract: {err}.") from None
    say(f"Made agents/{agent_id} (number {info.get('num', '?')}, port {info.get('port', '?')}) and registered it with "
        "the Orchestrator and the site publisher.")
    return dest


def _fill(text: str, values: dict, is_json: bool) -> str:
    out = text
    if not is_json:                                        # a quoted number becomes a bare one (TOML wants an integer)
        for k in ("num", "port"):
            out = out.replace('"{{%s}}"' % k, str(values[k]))
    safe = {k: (json.dumps(str(v))[1:-1] if is_json else str(v)) for k, v in values.items()}
    return PLACEHOLDER.sub(lambda m: safe.get(m.group(0)[2:-2], m.group(0)), out)


def _free_number(layout: Layout) -> int:
    parts, _ = load_parts(layout.root)
    used_ports = set()
    for p in parts:
        for spec in (p.running, p.stop):
            if spec and spec.get("kind") == "port":
                try:
                    used_ports.add(int(str(spec["value"]).split("/")[0]))
                except ValueError:
                    pass
    try:
        import tomllib
    except ImportError:                                    # pragma: no cover
        tomllib = None
    numbers = set()
    for f in agents_dir(layout).glob("*/agent.toml"):
        try:
            n = tomllib.loads(f.read_text(encoding="utf-8")).get("number") if tomllib else None
        except (OSError, ValueError):
            continue
        if isinstance(n, int):
            numbers.add(n)
    for n in range(FIRST_NUMBER, LAST_NUMBER + 1):
        if n not in numbers and BASE_PORT + n not in used_ports:
            return n
    raise AddAgentError(f"All agent numbers {FIRST_NUMBER} to {LAST_NUMBER} are taken. Remove one first.")


def _copy_only(layout: Layout, agent_id: str, title: str, about: str, say) -> Path:
    template = agents_dir(layout) / "_template"
    if not template.is_dir() or not (template / "suite.json").is_file():
        raise AddAgentError("The agents are not part of this install (agents/_template is missing), so an agent "
                            "cannot be added here. Use a Suite download that includes the agents.")
    dest = agents_dir(layout) / agent_id
    if dest.exists():
        raise AddAgentError(f"The folder agents/{agent_id} already exists. Pick another id.")
    num = _free_number(layout)
    values = {"id": agent_id, "title": title, "about": about or f"{title} is an agent added on this PC.",
              "num": num, "num2": f"{num:02d}", "port": BASE_PORT + num}
    try:
        for src in sorted(template.rglob("*")):
            rel = src.relative_to(template)
            if "__pycache__" in rel.parts or src.suffix == ".pyc" or rel.parts[0] in ("data", ".venv"):
                continue
            out = dest / Path(*[part.replace("{{id}}", agent_id) for part in rel.parts])
            if src.is_dir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            if src.suffix.lower() in TEXT:
                try:
                    text = src.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    shutil.copy2(src, out)
                    continue
                out.write_text(_fill(text, values, src.suffix.lower() == ".json"), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(src, out)
        data = read_json(dest / "suite.json")
        if not isinstance(data, dict):
            raise AddAgentError("The template's suite.json is not valid JSON.")
        try:
            validate(data, dest)
        except ContractError as err:
            raise AddAgentError(f"The template's suite.json does not fit the part contract: {err}.") from None
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    say(f"Made agents/{agent_id} from the template (number {num}, port {BASE_PORT + num}).")
    say("This install has no agents tool (agents/_shared/suitekit), so the agent is not registered with the "
        "Orchestrator or the site. Update the Suite to get that.")
    return dest


def add_agent(layout: Layout, agent_id: str, title: str, say=print, world=None, about: str = "",
              when: str = "") -> Path:
    """Returns the new agent's folder. Nothing is left behind when it fails. With a World and suitekit in the install it
    delegates to the agents' own tool; otherwise it copies the template (see the module text)."""
    title = title.strip() if isinstance(title, str) else title
    about = about.strip() if isinstance(about, str) else about
    check_names(layout, agent_id, title, about or "")
    if (agents_dir(layout) / agent_id).exists():
        raise AddAgentError(f"The folder agents/{agent_id} already exists. Pick another id.")
    if world is not None and has_suitekit(layout):
        dest = _via_suitekit(layout, world, agent_id, title, (about or "").strip(), (when or "").strip(), say)
    else:
        dest = _copy_only(layout, agent_id, title, (about or "").strip(), say)
    say("It shows in the Suite window now. Use Fix in its setup list to make its Python environment, then Start "
        "it there (or edit agent.py first).")
    return dest


def select(state, agent_id: str) -> None:
    """Adds the new agent to install.json's selected parts, so the window lists it and stop, start, remove and the
    kill switch cover it."""
    data = state.read()
    if agent_id not in data["selected"]:
        data["selected"] = list(data["selected"]) + [agent_id]
        state.save(data)
