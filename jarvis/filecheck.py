""""Check this deck" with PowerPoint in front, "check this model" with Excel in front (2026-12-25).
Free: plain rules on the PC (jarvis.deckproof, jarvis.modelaudit), no AI model, no network.

Like jarvis.office, whose window lookup it uses: taken only when that program's window is in front,
Office is never started, and its document is only asked for its path and whether it is saved. What
is checked is the file on disk. A deck is checked against the workbooks open in Excel, else the
newest .xlsx files in its folder.

Jarvis's own Python has no openpyxl or python-pptx, so the check runs as a child process with the
MarkItDown tool's Python, on a thread, with a time and a size cap. The report goes to
data/filecheck, never beside his file. File names go to the box only (chats.BoxOnly)."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote

from . import office
from .chats import BoxOnly
from .config import DATA_DIR, ROOT

log = logging.getLogger("jarvis.filecheck")

ACTIONS = frozenset({"check_file"})
DEFAULTS = {"enabled": True}
DIR = DATA_DIR / "filecheck"
WAIT_S = 2.0
TIME_CAP = 60.0
MAX_MB = {".pptx": 100, ".pptm": 100, ".xlsx": 25, ".xlsm": 25}
UNZIPPED_MB = 400                    # what the parts of a file may add up to once unpacked
FOLDER_BOOKS = 5
DECKS, BOOKS = (".pptx", ".pptm"), (".xlsx", ".xlsm")

OFF = "Checking decks and models is off."
AT_PC = "That needs you at the PC, so I didn't do it."
STILL = "I'm still checking the last one. Ask again when that's done."
WORKING = "Working on it. I'll tell you when the check is done."
STOPPED = "Stopped. Nothing was checked."
TOO_LONG = f"That took over {TIME_CAP:.0f} seconds, so I stopped it. Nothing was checked."
NO_PYTHON = ("I can't check files here: it needs openpyxl and python-pptx, which come with MarkItDown, "
             "and I don't find them. Nothing was checked.")
FAILED = "I couldn't check that file. Nothing was checked."
SAVE_FIRST = "Save the file once first: I check the copy on disk."
NO_LOCAL = ("This file opens from OneDrive or SharePoint and I can't find a copy on this PC. Sync or "
            "download it, then ask again. Nothing was checked.")
LAST_SAVED = "Checked the last saved copy."
NO_ASSUMPTIONS = "I can't judge the assumptions."

COMMANDS = [
    {"bucket": "reading", "action": "check_file", "title": "Check the numbers in a deck",
     "say": ["check this deck", "check the numbers in this deck", "check this deck against the model"],
     "does": "With PowerPoint in front, compares its numbers with the Excel files open (or those in its "
             "folder) and opens a report.",
     "notes": ["free, no AI", "only reads your files", "checks the saved copy"]},
    {"bucket": "reading", "action": "check_file", "title": "Check an Excel model",
     "say": ["check this model", "audit this spreadsheet"],
     "does": "With Excel in front, finds typed-in numbers, broken row formulas and balance errors, and "
             "opens a report.",
     "notes": ["free, no AI", "only reads your files", "can't judge assumptions"]},
]

_on = False
_hooks = None
_tools = None
_browser = None
_checking = threading.Lock()
_proc = None


def enable(cfg: dict | None = None, hooks=None, tools=None, browser=None) -> None:
    global _on, _hooks, _tools, _browser
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks
    _tools, _browser = tools, browser


def stop() -> None:
    global _on, _hooks, _tools, _browser
    _on, _hooks, _tools, _browser = False, None, None, None
    _kill(_proc)


# ---- the words ---------------------------------------------------------------------------

_VERB = r"(?:check|verify|audit|proof ?check)"
_THE = r"(?:this|these|the|my)"
_DECK = r"(?:deck|presentation|ppt|powerpoint|slides)"
_AGAINST = (r"(?: against (?:(?:the|my|this) )?(?:model|excel(?: file| sheet| model)?|workbook|"
            r"spreadsheet|numbers))?")
_DECK_RX = re.compile(rf"{office._POL}(?:{_VERB} {_THE} {_DECK}(?:'s)?(?: (?:numbers|figures))?|"
                      rf"{_VERB} (?:the )?(?:numbers|figures) (?:in|on|of) {_THE} {_DECK}){_AGAINST}{office._TAIL}")
_MODEL_RX = re.compile(rf"{office._POL}{_VERB} {_THE} (?:(?:financial |excel )?model|spreadsheet|workbook|"
                       rf"excel(?: file| model| sheet)?)(?: for (?:errors|mistakes|hard ?codes))?{office._TAIL}")
_KIND = {"powerpnt.exe": "deck", "excel.exe": "model"}


def _one(text: str) -> str | None:
    """"deck", "model" or None: what the whole request asks to have checked."""
    from .commands import normalize
    t = normalize((text or "").replace("\u2019", "'")).replace(".", " ").strip()
    return "deck" if _DECK_RX.fullmatch(t) else "model" if _MODEL_RX.fullmatch(t) else None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Whole requests only (a design rule), and only with the program of that file in front."""
    if not _on:
        return None
    kind = _one(text)
    if kind is None or alt and alt.strip() and _one(alt) != kind:
        return None
    try:
        hwnd = WORLD.foreground()
        exe = WORLD.exe_of(WORLD.pid_of(hwnd)).lower() if hwnd else ""
    except Exception:
        log.debug("couldn't read the window in front", exc_info=True)
        return None
    if _KIND.get(exe) != kind:
        return None
    return "check_file", {"kind": kind, "hwnd": hwnd}


# ---- Windows, Office and the child process (tests replace WORLD) -------------------------

class World(office.World):
    def python(self) -> str | None:
        """The MarkItDown tool's Python: it has openpyxl and python-pptx."""
        p = Path(os.environ.get("APPDATA") or "") / "uv" / "tools" / "markitdown" / "Scripts" / "python.exe"
        return str(p) if p.is_file() else None

    def sync_mounts(self) -> list[tuple[str, str]]:
        """OneDrive's and SharePoint's synced folders: (web address, folder on this PC)."""
        out = []
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\SyncEngines\Providers\OneDrive") as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                            out.append((str(winreg.QueryValueEx(key, "UrlNamespace")[0]),
                                        str(winreg.QueryValueEx(key, "MountPoint")[0])))
                    except OSError:
                        pass
        except (ImportError, OSError):
            pass
        return out

    def start(self, cmd: list[str]):
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", cwd=str(DIR),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def open(self, browser: str, url: str) -> None:
        from .browser import open_page
        open_page(browser, url)


WORLD = World()


def local_path(full: str) -> str | None:
    """The file on this PC for Office's FullName (a path, or a web address), else None."""
    if not full.lower().startswith(("http://", "https://")):
        return full if os.path.isfile(full) else None
    url = unquote(full)
    for space, mount in sorted(WORLD.sync_mounts(), key=lambda m: -len(m[0])):
        base = unquote(space).rstrip("/") + "/"
        if not url.lower().startswith(base.lower()):
            continue
        parts = [p for p in url[len(base):].split("/") if p]
        # his own OneDrive's addresses have the account's id first, its folder does not
        tries = [parts, parts[1:]] if "d.docs.live.net" in base.lower() else [parts]
        for p in tries:
            if p and ".." not in p and os.path.isfile(path := os.path.join(mount, *p)):
                return path
    return None


def refusal(path: str, ends: tuple) -> str:
    """Why this file won't be checked ("is ..."), else ""."""
    ext = os.path.splitext(path)[1].lower()
    want = ".pptx" if ends == DECKS else ".xlsx"
    if ext in (".xls", ".xlsb", ".ppt"):
        return f"is in the {ext} format: save it as {want} first"
    if ext not in ends:
        return f"isn't a {want} file"
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(8)
        if head == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":      # an encrypted file is no zip
            return "is password protected"
        if size > MAX_MB[ext] * 1024 * 1024:
            return f"is over {MAX_MB[ext]} MB, too big to check"
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > UNZIPPED_MB * 1024 * 1024:
                return "is too big once unpacked"
    except zipfile.BadZipFile:
        return f"isn't a readable {want} file"
    except OSError:
        return "couldn't be read"
    return ""


class _No(Exception):
    """Nothing is checked; the words are for the box."""


def _front(exe: str, hwnd: int) -> tuple[str, str, bool]:
    """(its name, its file on disk, has unsaved changes) for the document in front."""
    app, progid = office.APPS[exe]
    win = office._window(WORLD.running(progid), exe, hwnd)
    if win is None:
        raise _No(f"I can't reach this {app} window. If it's in Protected View, press Enable Editing, "
                  "then ask again.")
    doc = win.Presentation if exe == "powerpnt.exe" else win.Parent
    name = str(doc.Name)
    if not str(doc.Path or ""):
        raise _No(SAVE_FIRST)
    path = local_path(str(doc.FullName))
    if path is None:
        raise _No(NO_LOCAL)
    why = refusal(path, DECKS if exe == "powerpnt.exe" else BOOKS)
    if why:
        raise _No(f"{name} {why}, so I didn't check it.")
    return name, path, not bool(doc.Saved)


def _open_books() -> tuple[list, list[str]]:
    """([(name, path, unsaved)], why others that are open were left out)."""
    try:
        excel = WORLD.running("Excel.Application")
    except Exception as e:
        if office._busy(e):
            raise
        return [], []                   # Excel isn't running
    books, left = [], []
    for wb in list(excel.Workbooks):
        name = str(wb.Name)
        if name.lower().startswith("personal.xls"):        # Excel's own hidden macro file
            continue
        if not str(wb.Path or ""):
            left.append(f"{name} was never saved")
            continue
        path = local_path(str(wb.FullName))
        why = "has no copy on this PC" if path is None else refusal(path, BOOKS)
        if why:
            left.append(f"{name} {why}")
        else:
            books.append((name, path, not bool(wb.Saved)))
    return books, left


def _folder_books(folder: str) -> list:
    """The newest .xlsx files beside the deck, at most FOLDER_BOOKS."""
    found = []
    for p in Path(folder).glob("*.xlsx"):
        try:
            if not p.name.startswith("~$"):              # Excel's lock file
                found.append((p.stat().st_mtime, p))
        except OSError:
            pass
    good = (p for _, p in sorted(found, reverse=True) if not refusal(str(p), BOOKS))
    return [(p.name, str(p), False) for p, _ in zip(good, range(FOLDER_BOOKS))]


# ---- the words for the box ---------------------------------------------------------------

def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _deck_line(got: dict) -> str:
    parts = [_n(got[k], one, many) for k, one, many in (
        ("mismatch", "number doesn't match", "numbers don't match"),
        ("sum", "total is wrong", "totals are wrong"),
        ("change", "change is wrong", "changes are wrong"),
        ("conflict", "number differs between slides", "numbers differ between slides")) if got[k]]
    if got["look"]:
        parts.append(f"{got['look']} worth a look")
    if parts:
        line = ", ".join(parts) + "."
    elif got["matched"]:
        line = (f"Nothing found: {_n(got['matched'], 'number agrees', 'numbers agree')}, {got['quiet']} "
                f"couldn't be checked. {NO_ASSUMPTIONS}")
    else:
        line = (f"Nothing found, but I couldn't match any number to those files, so treat it as "
                f"unchecked. {NO_ASSUMPTIONS}")
    if got["unsaved_formulas"]:
        line += " Some formulas have no saved result and weren't compared: open that file and save it."
    return line


_MODEL = (("balance", "balance sheet column is out", "balance sheet columns are out"),
          ("error", "Excel error", "Excel errors"),
          ("sum", "SUM may miss a line", "SUMs may miss a line"),
          ("overwritten", "typed number over formulas", "typed numbers over formulas"),
          ("inconsistent", "formula unlike its row", "formulas unlike their row"),
          ("hardcode", "number typed into a formula", "formulas with typed numbers"),
          ("external", "link to another file", "links to other files"))


def _model_line(got: dict) -> str:
    parts = [(got[k], _n(got[k], one, many)) for k, one, many in _MODEL if got.get(k)]
    more = sum(n for n, _ in parts[3:])
    line = ", ".join([p for _, p in parts[:3]] + ([f"{more} more"] if more else []))
    line = line + "." if line else f"Nothing found. {NO_ASSUMPTIONS}"
    if got.get("nobalance"):
        line += " The balance wasn't checked: I found no total rows for it."
    if got.get("unchecked"):
        line += " The balance couldn't be worked out: open the file in Excel and save it."
    return line


# ---- the check ---------------------------------------------------------------------------

def _kill(proc) -> None:
    if proc is not None:
        try:
            proc.kill()
        except OSError:
            pass


def _check(kind: str, hwnd: int, state: dict):
    """Runs on its own thread, between com_start and com_end. The words for the box."""
    global _proc
    exe = "powerpnt.exe" if kind == "deck" else "excel.exe"
    app = office.APPS[exe][0]
    python = WORLD.python()
    if not python:
        return NO_PYTHON
    notes = []
    try:
        name, path, unsaved = _front(exe, hwnd)
        books, left = [], []
        if kind == "deck":
            books, left = _open_books()
            if not books:
                books = _folder_books(os.path.dirname(path))
            if not books:
                why = f" Left out: {'; '.join(left)}." if left else ""
                return BoxOnly("No usable Excel file is open or in the deck's folder. Open the workbook "
                               f"and ask again.{why}", "No Excel file to check the deck against.")
            used = f"Used {name} with {', '.join(b[0] for b in books)}."
            if left:
                notes.append(f"Left out: {'; '.join(left[:3])}.")
        else:
            used = f"Used {name}."
    except _No as e:
        return BoxOnly(str(e), "Nothing was checked.")
    except Exception as e:
        log.info("%s can't be reached (%s)", app, e.__class__.__name__)
        if office._busy(e):
            return f"{app} is busy: a cell is being edited or a window of its own is open. Finish that, then ask again."
        return f"I can't reach {app}, so nothing was checked."
    if unsaved or any(b[2] for b in books):
        notes.insert(0, LAST_SAVED)

    stem = os.path.splitext(name)[0][:80]
    DIR.mkdir(parents=True, exist_ok=True)
    out = DIR / f"{stem} - {'deck check' if kind == 'deck' else 'model audit'}.html"
    module = "jarvis.deckproof" if kind == "deck" else "jarvis.modelaudit"
    boot = ("import runpy, sys; sys.path.append(sys.argv.pop(1)); "
            "runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)")
    if state["stop"]:
        return STOPPED
    proc = state["proc"] = _proc = WORLD.start(
        [python, "-I", "-X", "utf8", "-c", boot, str(ROOT), module, str(out), path] + [b[1] for b in books])
    try:
        said, _ = proc.communicate(timeout=TIME_CAP)
    except subprocess.TimeoutExpired:
        _kill(proc)
        proc.communicate()
        log.info("filecheck: %s check over the time cap", kind)
        return TOO_LONG
    finally:
        _proc = None
    if state["stop"]:
        return STOPPED
    try:
        got = json.loads(said.strip().splitlines()[-1])
        error = got.get("failed")
    except (ValueError, IndexError, AttributeError):
        got, error = {}, "no answer"
    if error:
        log.warning("filecheck: %s check failed (%s)", kind, error)
        return NO_PYTHON if error in ("ModuleNotFoundError", "ImportError") else FAILED
    line = _deck_line(got) if kind == "deck" else _model_line(got)
    log.info("filecheck: %s checked, %d files", kind, 1 + len(books))
    try:
        if not _on:
            raise RuntimeError("Jarvis is stopping")
        WORLD.open(str(_browser or ""), out.as_uri())
        line += " Report opened."
    except Exception as e:
        log.warning("filecheck: couldn't open the report (%s)", e.__class__.__name__)
        line += " The report is in data\\filecheck, but I couldn't open it."
    return BoxOnly("\n".join([line, used] + notes), "Checked a file.")


def run(kind: str, hwnd: int):
    if not _on:
        return OFF
    if getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    if not _checking.acquire(blocking=False):
        return STILL
    hooks, lock, done = _hooks, threading.Lock(), threading.Event()
    state = {"text": "", "late": False, "stop": False, "proc": None}

    def work() -> None:
        started = False
        try:
            WORLD.com_start()
            started = True
            text = _check(kind, hwnd, state)
        except Exception as e:
            log.warning("filecheck failed (%s)", e.__class__.__name__)    # its words may name a file
            text = FAILED
        finally:
            if started:
                WORLD.com_end()
            _checking.release()
        with lock:
            state["text"] = text
            late = state["late"]
            done.set()
        if late and _on and hooks is not None:
            hooks.show(text, status="Check")

    try:
        threading.Thread(target=work, daemon=True, name="filecheck").start()
    except Exception:
        _checking.release()
        raise
    stopped = getattr(hooks, "cancelled", None)
    until = time.monotonic() + WAIT_S
    while not done.wait(0.05) and time.monotonic() < until:
        if stopped is not None and stopped():
            state["stop"] = True
            _kill(state["proc"])
            return STOPPED
    with lock:
        if done.is_set():
            return state["text"]
        state["late"] = True
    return WORKING


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    kind, hwnd = str(a.get("kind") or ""), int(a.get("hwnd") or 0)
    if not _on or kind not in ("deck", "model") or not hwnd:
        raise ToolError("Open the PowerPoint or Excel file in front, then ask me to check it.")
    return Plan(f"Check  ·  {kind}", lambda: run(kind, hwnd))
