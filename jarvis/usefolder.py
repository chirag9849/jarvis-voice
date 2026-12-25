""""Use the Downloads folder" with a Save or Open window in front (2026-12-25, new ability 12:
about 158 such windows in 30 days). That window goes to the folder; he presses Save or Open
himself. Free: no model.

Taken only when the window in front is Windows' own Save / Open window (class #32770 with a
file name box); else `match` says no and the words go on as before ("go to the barplot
folder" opens it in Explorer). Folder pickers ("Select Folder") have no file name box and
are left alone: there Enter would choose the folder.

How it moves: the folder's full path, with a backslash at the end, goes into the file name
box; the window's own default button is told once; the old name is put back. All by window
messages to that one window, never key presses. The default button is told only while the
box holds exactly that path and the folder exists, so it can only move the window. It is a
message that waits for the window (not a posted Enter): the old name can never go back in
before the path was read, which would save under it. A window that doesn't answer keeps the
path in its box, and he is told.

The folder is found as "open X folder" finds it (saved places, Windows' own folders, drives,
the file index), but two folders that fit are listed with numbers, never picked.
"""
from __future__ import annotations

import logging
import os
import re

log = logging.getLogger("jarvis.usefolder")

ACTIONS = frozenset({"dialog_folder"})
DEFAULTS = {"enabled": True}
SHOWN = 5                    # folders listed when several fit

COMMANDS = [
    {"bucket": "pc", "action": "dialog_folder", "title": "Go to a folder in a Save or Open window",
     "say": ["use the Downloads folder", "go to the barplot folder", "save it in Documents"],
     "does": "With a Save or Open window in front, moves that window to the folder and keeps the "
             "file name. You press Save or Open.",
     "notes": ["free, no AI", "never presses Save or Open", "asks when two folders fit"]},
]

_on = False
_hooks = None
_files = None
_memory = None


def enable(cfg: dict | None = None, hooks=None, tools=None) -> None:
    global _on, _hooks, _files, _memory
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks
    _files, _memory = getattr(tools, "files", None), getattr(tools, "memory", None)


def stop() -> None:
    global _on, _hooks, _files, _memory
    _on, _hooks, _files, _memory = False, None, None, None


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|will you|please|jarvis|okay|ok|hey|just|and|now|so) )*"
_TAIL = r"(?: (?:please|for me|jarvis|okay|ok))*"
_DRV = r"(?:[c-z][ -]?drive|drive [c-z])"
_USE = re.compile(rf"{_POL}(?:use|go to|go into) (?:the |my )?(?P<place>.+?){_TAIL}")
_SAVE = re.compile(rf"{_POL}save(?: (?:it|this|that|(?:the|this|that) file))? "
                   rf"(?:in|into|to|inside|under) (?:the |my )?(?P<place>.+?){_TAIL}")
_HINDI = re.compile(rf"{_POL}(?:(?:isko|isse|ise|is file ko) )?(?P<place>.+? folder) "
                    rf"(?:(?:mein|me|mai|main) (?:save (?:karo|kar do|kardo|karna)|jao|chalo)|"
                    rf"use (?:karo|kar lo|karlo)){_TAIL}")
_FOLDER = re.compile(rf"(?P<name>.+?) (?:folder|directory)(?P<drive> (?:in|on|of) (?:the |my )?{_DRV})?")
_CALLED = re.compile(r"folder (?:called |named )?(?P<name>.+)")
# No folder's name: "this folder", "the same folder", "a folder", "the parent folder".
_VAGUE = re.compile(r"(?:this|that|same|current|here|a|an|another|some|any|parent|previous|last|"
                    r"next|other|which|what|is|isi|ye|yeh|usi|wahi)\b|new$")
# "save it to ..." without the word "folder" that means something else.
_NOT_PLACE = re.compile(r"\b(?:later|memory|brain|playlist|liked|library|clipboard|pdf|format)\b")


def _place(said: str, bare: bool) -> str | None:
    """The folder's name in the words after the verb; bare: the word "folder" may be left out."""
    m = _CALLED.fullmatch(said)
    if m:
        name = m["name"]
    elif (m := _FOLDER.fullmatch(said)):
        name = m["name"] + (m["drive"] or "")
    elif re.fullmatch(_DRV, said) or bare and not _NOT_PLACE.search(said):
        name = said
    else:
        return None
    if _VAGUE.match(name) or len(name.split()) > 7 or re.search(r"\b(?:and|then)\b", name):
        return None
    return name


def _one(text: str) -> str | None:
    from .commands import normalize
    t = normalize(text or "").replace("’", "'")
    for rx, bare in ((_USE, False), (_SAVE, True), (_HINDI, False)):
        m = rx.fullmatch(t)
        if m:
            return _place(m["place"], bare)
    return None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Whole requests only (a design rule), and only with a Save or Open window in front."""
    if not _on:
        return None
    name = _one(text)
    if name is None:
        return None
    other = _one(alt) if alt else None
    if alt and alt.strip() and other is None and \
            not re.search(r"\b(?:folder|directory|drive|save)\b", alt.lower()):
        return None                          # the other hearing is about something else
    try:
        hwnd = WORLD.foreground()
        if not name_box(WORLD, hwnd):
            return None
        pid = WORLD.pid_of(hwnd)
    except Exception:
        log.debug("couldn't read the window in front", exc_info=True)
        return None
    return "dialog_folder", {"name": name, "alt": other or "", "hwnd": hwnd, "pid": pid}


# ---- the window (tests replace WORLD) ----------------------------------------------------

def name_box(w, hwnd: int) -> int:
    """The file name box of a standard Save or Open window, else 0."""
    if not hwnd or w.class_name(hwnd) != "#32770" or not w.usable(hwnd):
        return 0
    found = []
    for child in w.children(hwnd):
        if w.class_name(child) != "Edit" or not w.visible(child):
            continue
        up = _above(w, child, hwnd)
        classes = [w.class_name(h) for h in up]
        opening = any(c == "ComboBoxEx32" and w.ctrl_id(h) == 1148 for c, h in zip(classes, up))
        saving = classes[:2] == ["ComboBox", "FloatNotifySink"] and "DUIViewWndClassName" in classes
        if opening or saving:
            found.append(child)
    return found[0] if len(found) == 1 else 0


def _above(w, child: int, top: int) -> list:
    """The windows between `child` and the dialog, nearest first."""
    up, h = [], w.parent(child)
    while h and h != top and len(up) < 12:
        up.append(h)
        h = w.parent(h)
    return up


def _address(w, hwnd: int) -> str:
    """What the window's address bar says, "" when it can't be read."""
    for child in w.children(hwnd):
        if w.class_name(child) == "ToolbarWindow32" and \
                any(w.class_name(h) == "Breadcrumb Parent" for h in _above(w, child, hwnd)):
            return w.text(child) or ""
    return ""


class World:
    """Win32 window messages. Its own user32: types set on the shared one would break others."""
    _u = None

    def _user32(self):
        if self._u is None:
            import ctypes
            from ctypes import wintypes as t
            u = ctypes.WinDLL("user32", use_last_error=True)
            for fn, res, args in (
                    ("GetForegroundWindow", t.HWND, []), ("GetParent", t.HWND, [t.HWND]),
                    ("GetClassNameW", ctypes.c_int, [t.HWND, t.LPWSTR, ctypes.c_int]),
                    ("GetDlgCtrlID", ctypes.c_int, [t.HWND]), ("GetDlgItem", t.HWND, [t.HWND, ctypes.c_int]),
                    ("IsWindow", t.BOOL, [t.HWND]), ("IsWindowVisible", t.BOOL, [t.HWND]),
                    ("IsWindowEnabled", t.BOOL, [t.HWND]),
                    ("EnumChildWindows", t.BOOL, [t.HWND, ctypes.c_void_p, t.LPARAM]),
                    ("GetWindowThreadProcessId", t.DWORD, [t.HWND, ctypes.POINTER(t.DWORD)]),
                    ("SendMessageTimeoutW", ctypes.c_ssize_t, [t.HWND, ctypes.c_uint, ctypes.c_size_t,
                     ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)])):
                f = getattr(u, fn)
                f.restype, f.argtypes = res, args
            self._u = u
        return self._u

    def foreground(self) -> int:
        return int(self._user32().GetForegroundWindow() or 0)

    def pid_of(self, hwnd: int) -> int:
        import ctypes
        from ctypes import wintypes
        pid = wintypes.DWORD(0)
        self._user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def class_name(self, hwnd: int) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(256)
        self._user32().GetClassNameW(hwnd, buf, 256)
        return buf.value

    def children(self, hwnd: int) -> list:
        import ctypes
        from ctypes import wintypes
        out: list = []
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(h, _):
            out.append(int(h))
            return True
        callback = proc(each)
        self._user32().EnumChildWindows(hwnd, callback, 0)
        return out

    def parent(self, hwnd: int) -> int:
        return int(self._user32().GetParent(hwnd) or 0)

    def ctrl_id(self, hwnd: int) -> int:
        return int(self._user32().GetDlgCtrlID(hwnd))

    def visible(self, hwnd: int) -> bool:
        return bool(self._user32().IsWindowVisible(hwnd))

    def usable(self, hwnd: int) -> bool:
        """There, shown, and not behind a message box of its own."""
        u = self._user32()
        return bool(u.IsWindow(hwnd) and u.IsWindowVisible(hwnd) and u.IsWindowEnabled(hwnd))

    def exists(self, hwnd: int) -> bool:
        u = self._user32()
        return bool(u.IsWindow(hwnd) and u.IsWindowVisible(hwnd))

    def _send(self, hwnd: int, msg: int, wp: int, lp, ms: int = 1500) -> int | None:
        """The window's answer, or None: it didn't answer in time or Windows refused."""
        import ctypes
        out = ctypes.c_size_t(0)
        ok = self._user32().SendMessageTimeoutW(hwnd, msg, wp, lp, 0x0002, ms, ctypes.byref(out))
        return int(out.value) if ok else None      # 0x0002: SMTO_ABORTIFHUNG

    def text(self, hwnd: int) -> str | None:
        import ctypes
        buf = ctypes.create_unicode_buffer(2048)
        if self._send(hwnd, 0x000D, len(buf), ctypes.addressof(buf)) is None:     # WM_GETTEXT
            return None
        return buf.value

    def set_text(self, hwnd: int, text: str) -> bool:
        import ctypes
        buf = ctypes.create_unicode_buffer(text)
        return self._send(hwnd, 0x000C, 0, ctypes.addressof(buf)) == 1            # WM_SETTEXT

    def press_default(self, dialog: int, box: int) -> str:
        """The dialog's default button, with the file name box in focus (a chosen folder in
        the list would be opened instead). "done"; "no": nothing was sent; "busy": sent, no
        answer."""
        button = int(self._user32().GetDlgItem(dialog, 1) or 0)                   # IDOK
        if not button or self._send(dialog, 0x0028, box, 1) is None:              # WM_NEXTDLGCTL
            return "no"
        return "busy" if self._send(dialog, 0x0111, 1, button, 4000) is None else "done"

    def sleep(self, s: float) -> None:
        import time
        time.sleep(s)


WORLD = World()


# ---- finding the folder ------------------------------------------------------------------

def folders(name: str) -> list[str]:
    """The folders that name means: one, several (ask), or none. tools.NoDrive on a drive
    this PC doesn't have."""
    from .files import direct_place
    from .tools import windows_folder
    path = _memory.place(name) if _memory is not None else None
    for find in (windows_folder, direct_place):
        if path and os.path.isdir(path):
            return [path]
        path = find(name)
    if path and os.path.isdir(path):
        return [path]
    if _files is None:
        return []
    hits = [h for h in _files.search(name, "folder", limit=50) if h.score >= 0.5 and h.full]
    # Exact names first; the disk is asked about those only (a sleeping one takes seconds).
    return [h.path for h in hits if h.exact and os.path.isdir(h.path)] or \
        [h.path for h in hits if not h.exact and os.path.isdir(h.path)]


# ---- moving the window -------------------------------------------------------------------

GONE = "The Save or Open window isn't in front any more, so I didn't touch it."
_NTH = {w: i for i, words in enumerate(
    ("1 one first 1st ek pehla", "2 two second 2nd do doosra dusra", "3 three third 3rd teen teesra",
     "4 four fourth 4th char chautha", "5 five fifth 5th paanch"), 1) for w in words.split()}
_PICK = re.compile(r"(?:(?:use|open|go to|pick|take) )?(?:the )?(?:number |option )?(?P<n>\w+)"
                   r"(?: (?:one|folder|wala))?")


def _front(w, hwnd: int, pid: int) -> int:
    """The file name box, only while that very window is still in front."""
    return name_box(w, hwnd) if w.foreground() == hwnd and w.pid_of(hwnd) == pid else 0


def move(hwnd: int, pid: int, path: str) -> str:
    from .tools import Failed
    w = WORLD
    if not os.path.isdir(path):
        return Failed(f"{path} isn't there any more, so I didn't touch the window.")
    box = _front(w, hwnd, pid)
    if not box:
        return Failed(GONE)
    old = w.text(box)
    if old is None:
        return Failed("I couldn't read the file name box, so I didn't touch the window.")
    target = path.rstrip("\\/") + os.sep

    def put_back() -> str:
        """"" once the box holds his file name again, else what to tell him."""
        for _ in range(3):
            at = name_box(w, hwnd) or box
            if w.text(at) == old:
                return ""
            w.set_text(at, old)
            w.sleep(0.2)
        return f" I couldn't put your file name back. It was \"{old}\"."

    before = _address(w, hwnd)
    stopped = getattr(_hooks, "cancelled", None)
    if not w.set_text(box, target) or w.text(box) != target or _front(w, hwnd, pid) != box or \
            stopped is not None and stopped():
        return Failed("The window didn't move: I pressed nothing." + put_back())
    sent = w.press_default(hwnd, box)
    if sent == "no":
        return Failed("The window didn't move: I pressed nothing." + put_back())
    if sent == "busy":
        # Its answer may still come: the box keeps the path, so that can only move it.
        return Failed(f"The window didn't answer. Its file name box may still hold {target} "
                      f"instead of \"{old}\": look before you press anything.")
    moved = False
    for _ in range(20):
        w.sleep(0.1)
        if not w.exists(hwnd):
            return Failed(f"The window closed when I sent it the folder, which it shouldn't. I can't "
                          f"tell whether anything was saved or opened: check {path}.")
        if w.text(name_box(w, hwnd) or box) != target or _address(w, hwnd) != before:
            moved = True
            break
    w.sleep(0.4)                  # the new folder may rewrite the box once more
    lost = put_back()
    now = _address(w, hwnd)
    leaf = os.path.basename(path.rstrip("\\/")) or path[:2]
    if not moved or now and leaf.lower() not in now.lower():
        return Failed(f"I sent the window to {path}, but I can't see that it went there. Check the "
                      f"folder before you press anything." + lost)
    return f"In {path}. Save or Open is yours." + lost


def go(name: str, alt: str, hwnd: int, pid: int):
    from .tools import Failed, NoDrive, Question
    try:
        found = folders(name)
        if alt and alt != name:
            # The other hearing: another folder is a doubt; the only folder is the one.
            second = folders(alt)
            if not found:
                found = second
            elif len(found) == len(second) == 1 and found != second:
                found = found + second
    except NoDrive as e:
        return Failed(str(e))
    if not found:
        more = " I'm still indexing your drives." if getattr(_files, "building", False) else ""
        return Failed(f"I couldn't find a folder called \"{name}\", so I didn't touch the window.{more}")
    if len(found) == 1:
        return move(hwnd, pid, found[0])
    shown = found[:SHOWN]
    lines = [f"{len(found)} folders fit \"{name}\". Say the number."]
    lines += [f"{i}. {p}" for i, p in enumerate(shown, 1)]
    if len(found) > SHOWN:
        lines.append("Not the one? Say it with its drive, or with more of its name.")

    def answer(text: str):
        from . import answers
        from .commands import normalize
        if answers.is_cancel(text):
            return "Okay, I left the window as it is."
        m = _PICK.fullmatch(normalize(text or ""))
        n = _NTH.get(m["n"]) if m else None
        if n is None or n > len(shown):
            return None
        return move(hwnd, pid, shown[n - 1])
    return Question("\n".join(lines), answer)


def plan(name: str, args: dict | None = None):
    from .tools import Plan
    a = dict(args or {})
    said = str(a.get("name") or "")
    return Plan(f"Folder  ·  {said}",
                lambda: go(said, str(a.get("alt") or ""), int(a.get("hwnd") or 0),
                           int(a.get("pid") or 0)))
