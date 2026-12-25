"""One file into a folder by voice (2026-12-25): "move my last download to the Valuation folder",
"move this file to the Invoices folder". Free: no model.

`move_file {what: latest | selected, kind, folder}`:
- latest: the newest file in Downloads, by the later of created and modified. A download that
  isn't finished is said, never moved.
- selected: exactly one item selected in the folder window in front. Without such a window
  `match` says no and the words go on as before.

The folder is found as jarvis.usefolder finds it; several that fit are listed with numbers.
Never moved: programs, folders, a file another program has open, a file whose name is already
there (nothing is ever overwritten). What it says is what it saw afterwards. "Undo that"
(jarvis.stage) puts the file back while it is unchanged and its old place is free.

A refusal is plain text, never tools.Failed: that asks Claude for another way, and there is
none that is safe here. `WORLD` holds every Windows call (tests replace it).
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import stat

log = logging.getLogger("jarvis.filing")

ACTIONS = frozenset({"move_file"})
DEFAULTS = {"enabled": True}
SHOWN = 5                    # folders listed when several fit
UNFINISHED = (".crdownload", ".part", ".tmp", ".opdownload", ".!qb", ".aria2")     # lower case

COMMANDS = [
    {"bucket": "pc", "action": "move_file", "title": "Move a file to a folder",
     "say": ["move my last download to the Valuation folder", "move my last PDF to the barplot folder",
             "move this file to the Invoices folder", "last download Valuation folder mein daal do"],
     "does": "Moves the newest file in Downloads, or the one file selected in the folder window in "
             "front. \"Undo that\" puts it back.",
     "notes": ["free, no AI", "never overwrites a file", "never moves programs or folders",
               "asks when two folders fit", "Hindi works"]},
]

_on = False
_hooks = None


def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks


def stop() -> None:
    global _on, _hooks
    _on, _hooks = False, None


# ---- the words ---------------------------------------------------------------------------

# kind -> the endings it means
KINDS = {
    "pdf": {"pdf"},
    "word": {"doc", "docx", "docm", "rtf", "odt"},
    "excel": {"xls", "xlsx", "xlsm", "xlsb", "csv", "ods"},
    "powerpoint": {"ppt", "pptx", "pptm", "odp"},
    "picture": {"jpg", "jpeg", "png", "webp", "gif", "heic", "bmp", "tif", "tiff", "svg"},
    "video": {"mp4", "m4v", "mkv", "mov", "avi", "webm", "wmv"},
    "zip": {"zip", "rar", "7z"},
}
_KIND_WORDS = {
    "pdf": r"pdfs?", "word": r"word|docx?", "excel": r"excel|spread ?sheet|xlsx?|csv",
    "powerpoint": r"power ?point|presentation|pptx?", "picture": r"picture|photo|image|pic",
    "video": r"video", "zip": r"zip"}
_KIND = "(?:" + "|".join(_KIND_WORDS.values()) + ")"
_THING = rf"(?:{_KIND}(?: (?:file|document|doc))?|file|document)"
_POL = r"(?:(?:can you|could you|will you|please|jarvis|okay|ok|hey|just|and|now|so) )*"
_TAIL = r"(?: (?:please|for me|jarvis|okay|ok))*"
_LAST = r"(?:last|latest|newest|most recent|recent)"
# 2026-12-25: Windows' own folders need no word "folder" ("move my last download to documents").
_OWN = "documents|desktop|pictures|music|videos|downloads"
# "The last file" alone may be the last one of a list: a plain file must be a download.
_LATEST = (rf"(?:{_LAST} (?:(?:{_THING} )?download|downloaded {_THING}|{_KIND}(?: (?:file|document|doc))?)|"
           rf"{_THING} (?:that )?i (?:just |last )?downloaded(?: just now| last)?)")
_ENGLISH = re.compile(rf"{_POL}(?:move|shift|shif|transfer|put|send) "
                      rf"(?:(?:my |the )?(?P<latest>{_LATEST})|(?:this|the selected) (?P<this>{_THING})) "
                      rf"(?:over )?(?:to|into|in|inside|under) (?:the |my )?(?P<place>.+?){_TAIL}")
_HINDI = re.compile(
    rf"{_POL}(?:(?:mera |meri |mere |my |the )?(?P<latest>{_LAST} (?:wal[aie] )?(?:(?:{_THING} )?download|"
    rf"downloaded {_THING}|{_KIND}(?: file)?)(?: wal[aie] (?:file|pdf))?)|"
    rf"(?:is|iss|ye|yeh|this) (?P<this>{_THING}))(?: ko)? (?:the |my |mere |meri )?(?P<place>.+? folder|{_OWN})"
    rf"(?: ke (?:andar|andhar))?(?: (?:mein|me|mai|main|men|par|pe))? "
    rf"(?:(?:move|shift|transfer) (?:kar ?(?:do|de|dena|dijiye|lo)|karo|karna)|"
    rf"(?:daal|dal|rakh|bhej) ?(?:do|de|dena|dijiye|lo|o)){_TAIL}")


def _kind(words: str) -> str:
    return next((k for k, rx in _KIND_WORDS.items() if re.search(rf"\b(?:{rx})\b", words)), "")


def _read(text: str) -> dict | None:
    from .commands import normalize
    from .usefolder import _place
    t = normalize(text or "").replace("’", "'")
    m = _ENGLISH.fullmatch(t) or _HINDI.fullmatch(t)
    if not m:
        return None
    folder = m["place"] if re.fullmatch(_OWN, m["place"]) else _place(m["place"], False)
    if not folder:
        return None
    return {"what": "latest" if m["latest"] else "selected",
            "kind": _kind(m["latest"] or m["this"]), "folder": folder}


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule). False: the two hearings ask for different things."""
    if not _on:
        return None
    a = _read(text)
    if a is None:
        return None
    if alt and alt.strip():
        b = _read(alt)
        if b is None:
            return None                      # extras still takes two that sound alike
        if (a["what"], a["kind"]) != (b["what"], b["kind"]):
            return False
        if a["folder"] != b["folder"]:
            a["alt"] = b["folder"]
    if a["what"] == "selected":
        try:
            if not WORLD.front_folder():
                return None
        except Exception:
            log.debug("couldn't read the window in front", exc_info=True)
            return None
    return "move_file", a


# ---- Windows (tests replace WORLD) -------------------------------------------------------

class World:
    def downloads(self) -> str:
        """Windows' own Downloads folder, also when he moved it (as in control_hands)."""
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\Windows\\"
                                "CurrentVersion\\Explorer\\User Shell Folders") as k:
                at = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            at = os.path.expandvars(at)
            if os.path.isdir(at):
                return at
        except Exception:
            log.debug("no Downloads folder in the registry", exc_info=True)
        return os.path.join(os.path.expanduser("~"), "Downloads")

    def front_folder(self) -> int:
        """The folder window in front, else 0."""
        import ctypes
        from ctypes import wintypes as t
        u = ctypes.WinDLL("user32")
        u.GetForegroundWindow.restype = t.HWND
        u.GetClassNameW.argtypes = [t.HWND, t.LPWSTR, ctypes.c_int]
        hwnd = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, buf, 256)
        return int(hwnd or 0) if buf.value == "CabinetWClass" else 0

    def selected_files(self, hwnd: int) -> list[str] | None:
        """What is selected in this folder window (control_hands.selected_files). None: it
        can't be told. The tabs of a window share its number: the one its title names."""
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitialize()
            mine = True
        except OSError:
            mine = False                     # this thread has COM already, of another kind
        try:
            return self._selected(comtypes.client, hwnd)
        except Exception:
            log.debug("couldn't read the folder's selection", exc_info=True)
            return None
        finally:
            if mine:
                comtypes.CoUninitialize()

    def _selected(self, client, hwnd: int) -> list[str] | None:
        shell = client.CreateObject("Shell.Application", dynamic=True)
        tabs = [w for w in shell.Windows() if int(w.HWND) == int(hwnd)]
        if len(tabs) > 1:
            title = self.title(hwnd)
            tabs = [w for w in tabs if re.match(re.escape(str(w.LocationName)) + r"(?: - | and |$)", title)]
        if len(tabs) != 1:
            return None
        items = tabs[0].Document.SelectedItems()
        return [str(items.Item(i).Path) for i in range(items.Count)]

    def title(self, hwnd: int) -> str:
        import ctypes
        from ctypes import wintypes as t
        u = ctypes.WinDLL("user32")
        u.GetWindowTextW.argtypes = [t.HWND, t.LPWSTR, ctypes.c_int]
        buf = ctypes.create_unicode_buffer(1024)
        u.GetWindowTextW(hwnd, buf, 1024)
        return buf.value

    @contextlib.contextmanager
    def hold(self, path: str):
        """The file, open for reading and shared for reading only: Windows refuses (OSError)
        while any program can write it, and lets none start until this ends."""
        import ctypes
        from ctypes import wintypes as t
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = t.HANDLE
        k.CreateFileW.argtypes = [t.LPCWSTR, t.DWORD, t.DWORD, t.LPVOID, t.DWORD, t.DWORD, t.HANDLE]
        k.CloseHandle.argtypes = [t.HANDLE]
        h = k.CreateFileW(path, 0x80000000, 1, None, 3, 0x80, None)     # READ, SHARE_READ, EXISTING
        if h is None or h == t.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            k.CloseHandle(h)

    def copy(self, src: str, dst: str) -> str:
        """For a move to another drive: Windows' own copy, which keeps the "from the internet"
        mark and fails when the name is there (shutil's would write over it)."""
        import ctypes
        from ctypes import wintypes as t
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CopyFileW.argtypes = [t.LPCWSTR, t.LPCWSTR, t.BOOL]
        if not k.CopyFileW(src, dst, True):
            raise ctypes.WinError(ctypes.get_last_error())
        return dst


WORLD = World()


# ---- which file --------------------------------------------------------------------------

def _ending(name: str) -> str:
    return os.path.splitext(name)[1].lower().lstrip(".")


def _unfinished(path: str) -> bool:
    """By its own name, or by the helper file beside it (aria2 and Firefox keep "x.iso.aria2" /
    "x.pdf.part" next to a file that has its final name already)."""
    return path.lower().endswith(UNFINISHED) or any(os.path.lexists(path + u) for u in UNFINISHED)


def _latest(kind: str) -> tuple[str, str]:
    """(path, "") or ("", why not)."""
    root, best = WORLD.downloads(), None
    try:
        names = os.listdir(root)
    except OSError:
        return "", "I couldn't read your Downloads folder, so I moved nothing."
    for name in names:
        path = os.path.join(root, name)
        try:
            st = os.stat(path)
        except OSError:
            continue                         # it got another name just now
        if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x6:
            continue                         # a folder; hidden or Windows' own (desktop.ini)
        inner, end = os.path.splitext(name)
        if kind and _ending(name) not in KINDS[kind]:
            # An unfinished download may be the one he means: by the name inside its name, or
            # when the browser hasn't given it one ("Unconfirmed 123.crdownload").
            if end.lower() not in UNFINISHED or _ending(inner) and _ending(inner) not in KINDS[kind]:
                continue
        at = max(st.st_mtime, getattr(st, "st_birthtime", st.st_ctime))
        if best is None or at > best[0]:
            best = at, path
    if best is None:
        return "", f"There is no {kind + ' ' if kind else ''}file in your Downloads folder."
    name = os.path.basename(best[1])
    if _unfinished(best[1]):
        return "", f"Your newest download isn't finished yet ({name}), so I moved nothing."
    return best[1], ""


def _picked(kind: str) -> tuple[str, str]:
    hwnd = WORLD.front_folder()
    if not hwnd:
        return "", "There is no folder window in front any more, so I moved nothing."
    files = WORLD.selected_files(hwnd)
    if files is None:
        return "", "I couldn't read what is selected in that window, so I moved nothing."
    if len(files) != 1:
        return "", (f"{len(files)} items are selected. I move one file at a time." if files else
                    "Nothing is selected in that window. Select the file first.")
    name = os.path.basename(files[0])
    if _unfinished(files[0]):
        return "", f"{name} isn't finished downloading yet, so I moved nothing."
    if kind and os.path.isfile(files[0]) and _ending(name) not in KINDS[kind]:
        return "", f"The selected file is {name}, not a {kind} file, so I moved nothing."
    return files[0], ""


# ---- moving ------------------------------------------------------------------------------

def _refusal(src: str, folder: str) -> str:
    """Why this file can't go there, "" when it can."""
    from .control_fetch import PROGRAMS, right_name
    name = os.path.basename(src)
    if os.path.isdir(src):
        return f"{name} is a folder. I only move files."
    if not os.path.isfile(src):
        return f"{name} isn't a file I can move."
    if _ending(name) in PROGRAMS or not right_name(name):
        return f"{name} is a program or a shortcut, so I didn't move it."
    if not os.path.isdir(folder):
        return f"{folder} isn't there any more, so I moved nothing."
    if os.path.samefile(os.path.dirname(src), folder):
        return f"{name} is already in {folder}."
    if os.path.lexists(os.path.join(folder, name)):
        return f"{folder} already has a {name}, so I moved nothing."
    return ""


def _shift(src: str, dst: str) -> str:
    """Move one file to a free name: "" when it is there in full, else what went wrong."""
    name, copied = os.path.basename(src), []
    try:
        with WORLD.hold(src):                # refused while a program can still write it: a
            st = os.stat(src)                # writer that shares everything passes the rename
        size, was = st.st_size, (st.st_size, st.st_mtime_ns)
        os.rename(src, src)                  # Windows refuses this while a program holds it
    except OSError:
        return f"{name} is open in another program, so I didn't move it. Close it there first."

    def copy(a: str, b: str) -> str:         # another drive; the original goes only after this
        with WORLD.hold(a):                  # nobody writes it while it is copied
            WORLD.copy(a, b)
            copied.append(b)
            now = os.stat(a)
            if (now.st_size, now.st_mtime_ns) != was or os.path.getsize(b) != size:
                raise OSError("the copy isn't the whole file")
        return b
    try:
        shutil.move(src, dst, copy_function=copy)
    except OSError as e:
        log.warning("filing: a move failed (%s)", type(e).__name__)
        if copied and os.path.isfile(src):
            try:
                os.chmod(dst, stat.S_IWRITE)
                os.remove(dst)               # our own copy; the original is there
            except OSError:
                return f"{name} is still in its old place, but a copy stayed in {os.path.dirname(dst)}."
        if os.path.isfile(src):
            return f"Windows didn't let me move {name}. It is still in its old place."
        return f"The move of {name} went wrong. Look for it in {os.path.dirname(dst)}."
    if os.path.lexists(src) or not os.path.isfile(dst) or os.path.getsize(dst) != size:
        return f"I can't see that {name} arrived in full. Check {os.path.dirname(dst)}."
    return ""


def move(src: str, folder: str) -> str:
    from . import stage
    why = _refusal(src, folder)
    if why:
        return why
    stopped = getattr(_hooks, "cancelled", None)
    if stopped is not None and stopped():
        return "Stopped: I moved nothing."
    name = os.path.basename(src)
    dst = os.path.join(folder, name)
    why = _shift(src, dst)
    if why:
        return why
    st = os.stat(dst)
    left = st.st_size, st.st_mtime_ns

    def still() -> bool:
        try:
            now = os.stat(dst)
        except OSError:
            return False
        return (now.st_size, now.st_mtime_ns) == left and not os.path.lexists(src) and \
            os.path.isdir(os.path.dirname(src))

    def back() -> str:
        return _shift(dst, src) or f"Put {name} back in {os.path.dirname(src)}."
    stage.note("move_file", "file", still, back)
    return f"Moved {name} to {folder}." + (" Say undo to put it back." if stage.on() else "")


_YES = re.compile(r"(?:(?:yes|yeah|yep|yup|haan?|sure|ok|okay|ji|right|correct|do it|move it|go ahead|"
                  r"that one|please|kar do)(?: |$))+")
_NO = re.compile(r"(?:(?:no|nahi) )?(?:not that(?: one)?|(?:don't|do not)(?: move(?: it)?)?)")


def _exact(name: str, path: str) -> bool:
    """Is that folder's name what he said, not only part of it ("bank" / "Bankruptcy case")?"""
    from . import usefolder
    from .files import direct_place
    from .memory import _norm
    from .tools import windows_folder
    places = (getattr(usefolder._memory, "data", None) or {}).get("places") or {}
    if any(_norm(k) == _norm(name) for k, v in places.items() if v == path) or \
            path in (windows_folder(name), direct_place(name)):
        return True
    return usefolder._files is not None and any(
        h.exact and h.path == path for h in usefolder._files.search(name, "folder", limit=50))


def go(what: str, kind: str, folder: str, alt: str = ""):
    from . import stage, usefolder
    from .tools import NoDrive, Question
    stage.forget()                           # "undo" is about this one from now on
    src, why = (_picked if what == "selected" else _latest)(kind)
    if why:
        return why
    try:
        found = usefolder.folders(folder)
        if alt:
            # The other hearing: another folder is a doubt; the only folder is the one.
            second = usefolder.folders(alt)
            if not found or len(found) == len(second) == 1 and found != second:
                found = found + second
    except NoDrive as e:
        return str(e)
    if not found:
        more = " I'm still indexing your drives." if getattr(usefolder._files, "building", False) else ""
        return f"I couldn't find a folder called \"{folder}\", so I moved nothing.{more}"
    single = len(found) == 1
    if single and (_exact(folder, found[0]) or alt and _exact(alt, found[0])):
        return move(src, found[0])
    shown, name = found[:SHOWN], os.path.basename(src)
    if single:
        lines = [f"No folder is called just \"{folder}\". Move {name} to {found[0]}? Say yes or no."]
    else:
        lines = [f"{len(found)} folders fit \"{folder}\". Say the number for {name}."]
        lines += [f"{i}. {p}" for i, p in enumerate(shown, 1)]
    if len(found) > SHOWN:
        lines.append("Not the one? Say it with its drive, or with more of its name.")

    def answer(text: str):
        from . import answers
        from .commands import normalize
        t = normalize(text or "")
        if answers.is_cancel(text) or single and _NO.fullmatch(t):
            return "Okay, I moved nothing."
        m = usefolder._PICK.fullmatch(t)
        n = 1 if single and _YES.fullmatch(t) else usefolder._NTH.get(m["n"]) if m else None
        if n is None or n > len(shown):
            return None
        stage.forget()
        said = move(src, shown[n - 1])
        # An answer isn't kept as the last command, and "undo" is only about that one.
        ran = getattr(getattr(_hooks, "app", None), "_ran", None)
        if ran is not None:
            ran(text, "move_file", {"what": what, "kind": kind, "folder": folder}, did=said)
        return said
    return Question("\n".join(lines), answer)


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan
    a = {k: str(v or "") for k, v in (args or {}).items()}
    what = "selected" if a.get("what") == "selected" else "latest"
    kind = a.get("kind", "") if a.get("kind") in KINDS else ""
    folder = a.get("folder", "")
    thing = "This file" if what == "selected" else f"Last {kind or 'download'}"
    return Plan(f"📁  {thing}  ·  {folder}", lambda: go(what, kind, folder, a.get("alt", "")))
