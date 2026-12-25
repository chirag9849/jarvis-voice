""""Save this as a PDF" with Word, Excel or PowerPoint in front (2026-12-25). Free: no model.

Taken only when the window in front is winword.exe, excel.exe or powerpnt.exe; else `match` says
no and the words go on as before. Office is never started: it asks the one that runs, through its
own COM object, for the document whose window handle is in front. None (Protected View, a cell
being edited): he is told, and nothing is made.

The PDF goes next to the document under its name; not saved yet or online (OneDrive gives an
https: address): Downloads. A taken name gets " (2)": nothing is ever written over, and the
document itself is only read, so there is nothing to undo.

The calls, read in Microsoft's pages and in Office's type libraries (never tried on his Office):
Word Document.ExportAsFixedFormat(path, 17); Excel sheet or workbook ExportAsFixedFormat(0, path);
PowerPoint Presentation.ExportAsFixedFormat(path, 2, 2). Not SaveCopyAs(path, 32): its page lists
no PDF. PrintRange has a default in the type library, so it is left out.

The export runs on its own thread: the command waits WAIT_S at most, then the box tells him when
the file is there, so a long one never holds up "stop" or the next command. Office can't be
stopped halfway. Results are plain text, not tools.Failed: that would start a paid second try
which clicks in his document.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time

from .scroll import _Win32

log = logging.getLogger("jarvis.office")

ACTIONS = frozenset({"save_pdf"})
DEFAULTS = {"enabled": True}
WAIT_S = 2.0

COMMANDS = [
    {"bucket": "pc", "action": "save_pdf", "title": "Save the open document as a PDF",
     "say": ["save this as a PDF", "export this as a PDF", "make this a PDF",
             "save the whole workbook as a PDF", "iska PDF bana do"],
     "does": "With Word, Excel or PowerPoint in front, makes a PDF next to the document (in "
             "Downloads when it isn't saved on this PC). Excel: the open sheet, or the whole workbook.",
     "notes": ["free, no AI", "never writes over a file", "Hindi works"]},
]

APPS = {"winword.exe": ("Word", "Word.Application"),
        "excel.exe": ("Excel", "Excel.Application"),
        "powerpnt.exe": ("PowerPoint", "PowerPoint.Application")}

_on = False
_hooks = None
_making = threading.Lock()           # one at a time: two could pick the same free name


def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks


def stop() -> None:
    global _on, _hooks
    _on, _hooks = False, None


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|will you|please|jarvis|okay|ok|hey|just|and|now|so) )*"
_TAIL = r"(?: (?:please|for me|now|jarvis|okay|ok))*"
_PDF = r"(?:an? |the )?(?:pdf|p d f)(?: file)?"
_NOUN = (r"(?:(?P<any>file|document)|(?P<word>doc|word (?:file|document|doc))|"
         r"(?P<excel>(?:excel )?(?:sheet|spreadsheet|worksheet)|excel(?: file)?|(?P<book>(?:excel )?workbook))|"
         r"(?P<ppt>presentation|slides|deck|ppt|powerpoint(?: file| presentation)?))")
_WHAT = rf"(?:this|it|(?:this |the |my )?(?P<whole>whole |entire |full )?{_NOUN})"
_SAVE = re.compile(rf"{_POL}(?:(?:save|export)(?: {_WHAT})? (?:as|to|into|in) {_PDF}|"
                   rf"(?:make|turn|convert) {_WHAT.replace('?P<', '?P<m_')} (?:(?:in)?to )?{_PDF}){_TAIL}")
_HINDI = re.compile(rf"{_POL}(?:(?:iska|iski|is (?:file|document|sheet) (?:ka|ki)) {_PDF} (?:bana|banao|bana do|banado|bana do na|"
                    rf"bana de|bana dena)|(?:isko|ise|isse|is (?:file|document|sheet) ko) {_PDF}(?: (?:mein|me|main))? "
                    rf"(?:bana|save|export|convert|badal)(?: (?:do|de|dena|karo|kar do|kardo))?){_TAIL}")


def _one(text: str) -> dict | None:
    """{"kind": the program his noun names or "", "whole": the workbook}; None: not this request."""
    from .commands import normalize
    t = normalize(text or "").replace(".", " ")
    if _HINDI.fullmatch(t):
        return {"kind": "", "whole": False}
    m = _SAVE.fullmatch(t)
    if not m:
        return None
    g = {k.removeprefix("m_"): v for k, v in m.groupdict().items() if v}
    kind = next((exe for name, exe in (("word", "winword.exe"), ("excel", "excel.exe"),
                                       ("ppt", "powerpnt.exe")) if name in g), "")
    return {"kind": kind, "whole": "book" in g or "whole" in g and "any" in g}


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Whole requests only (a design rule), and only with Word, Excel or PowerPoint in front."""
    if not _on:
        return None
    got = _one(text)
    if got is None or alt and alt.strip() and _one(alt) != got:
        return None                          # close hearings: extras asks again with one of them
    try:
        hwnd = WORLD.foreground()
        exe = WORLD.exe_of(WORLD.pid_of(hwnd)).lower() if hwnd else ""
    except Exception:
        log.debug("couldn't read the window in front", exc_info=True)
        return None
    if exe not in APPS or got["kind"] not in ("", exe):
        return None                          # "save this presentation" with Excel in front
    return "save_pdf", {"hwnd": hwnd, "exe": exe, "whole": got["whole"] and exe == "excel.exe"}


# ---- Windows and Office (tests replace WORLD) --------------------------------------------

class World(_Win32):
    """foreground / pid_of / exe_of are jarvis.scroll's."""

    def title(self, hwnd: int) -> str:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        buf = ctypes.create_unicode_buffer(1024)
        u.GetWindowTextW(hwnd, buf, 1024)
        return buf.value

    def com_start(self) -> None:
        import comtypes
        comtypes.CoInitialize()

    def com_end(self) -> None:
        import comtypes
        comtypes.CoUninitialize()

    def running(self, progid: str):
        """The Office that runs already; raises when there is none. Never starts one."""
        import comtypes.client
        return comtypes.client.GetActiveObject(progid, dynamic=True)

    def call(self, obj, name: str, *args) -> None:
        """A method by its name. Not obj.name(...): comtypes would first read it as a property,
        and keeps a circle of references that is let go of on some other thread."""
        com = obj._comobj
        com.Invoke(com.GetIDsOfNames(name)[0], *args)

    def downloads(self) -> str | None:
        from .tools import windows_folder
        return windows_folder("downloads")


WORLD = World()


# ---- the PDF -----------------------------------------------------------------------------

# Call rejected, retry later, and Excel's "a cell is being edited".
_BUSY = {0x80010001, 0x8001010A, 0x800AC472}


def _busy(e: Exception) -> bool:
    return bool(e.args) and isinstance(e.args[0], int) and e.args[0] & 0xFFFFFFFF in _BUSY


def _reason(e: Exception) -> str:
    """What Office said about its error, "" when nothing."""
    more = e.args[2] if len(e.args) > 2 else None
    said = more[0] if isinstance(more, tuple) and more else None
    return " ".join(said.split())[:160] if isinstance(said, str) else ""


def _window(office, exe: str, hwnd: int):
    """Office's own window object with this handle, or None."""
    wins = list(office.Windows)
    try:
        return next((w for w in wins if int(w.Hwnd) == hwnd), None)
    except Exception as e:
        if exe != "powerpnt.exe" or _busy(e):
            raise
    # PowerPoint's page doesn't list Hwnd (its type library does): else by the title.
    title = WORLD.title(hwnd)
    if "protected view" in title.lower():
        return None
    fits = [w for w in wins if w.Caption and title.startswith(str(w.Caption))]
    return fits[0] if len(fits) == 1 else None


def _free(folder: str, name: str) -> str:
    path, n = os.path.join(folder, f"{name}.pdf"), 2
    while os.path.lexists(path):
        path, n = os.path.join(folder, f"{name} ({n}).pdf"), n + 1
    return path


def _make(exe: str, hwnd: int, whole: bool) -> str:
    """Runs on its own thread, between com_start and com_end. The words for the box."""
    app = APPS[exe][0]
    unseen = (f"I can't reach this {app} window, so I made no PDF. If it's in Protected View, press "
              "Enable Editing, then say it again.")
    busy = (f"{app} is busy: a cell is being edited or a window of its own is open. Finish that, "
            "then say it again. I made no PDF.")
    try:
        office = WORLD.running(APPS[exe][1])
    except Exception as e:
        log.info("%s can't be reached (%s)", app, e.__class__.__name__)
        return busy if _busy(e) else unseen
    path = ""
    try:
        if exe == "excel.exe" and not office.Ready:
            return busy
        win = _window(office, exe, hwnd)
        if win is None:
            return unseen
        doc = {"winword.exe": lambda: win.Document, "excel.exe": lambda: win.Parent,
               "powerpnt.exe": lambda: win.Presentation}[exe]()
        name, home = str(doc.Name), str(doc.Path or "")
        if home:
            name = os.path.splitext(name)[0]
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(". ") or "Document"
        folder = home if home and os.path.isdir(home) else WORLD.downloads()    # https: is no folder
        if not folder:
            return "I couldn't find your Downloads folder, so I made no PDF."
        path = _free(folder, name)
        if exe == "winword.exe":
            WORLD.call(doc, "ExportAsFixedFormat", path, 17)          # wdExportFormatPDF
        elif exe == "excel.exe":
            WORLD.call(doc if whole else win.ActiveSheet, "ExportAsFixedFormat", 0, path)   # xlTypePDF
        else:                                                         # ppFixedFormatTypePDF, IntentPrint
            WORLD.call(doc, "ExportAsFixedFormat", path, 2, 2)
    except Exception as e:
        log.warning("%s: the PDF export failed (%s %s)", app, e.__class__.__name__,
                    e.args[0] if e.args else "")
        if _busy(e):
            return busy
        why = _reason(e)
        left = f" A broken file may be left: {path}." if path and os.path.lexists(path) else ""
        return f"{app} couldn't make the PDF" + (f": {why.rstrip('.')}." if why else ".") + left
    try:
        made = os.path.getsize(path) > 0
    except OSError:
        made = False
    if not made:
        return f"{app} gave no error, but there is no PDF in {folder}."
    log.info("%s: PDF made", app)
    return f"Saved {os.path.basename(path)}\nin {folder}"


def run(exe: str, hwnd: int, whole: bool) -> str:
    app = APPS[exe][0]
    if not _making.acquire(blocking=False):
        return "I'm still making the last PDF. Say it again when that one is done."
    hooks, lock, done = _hooks, threading.Lock(), threading.Event()
    state = {"text": "", "late": False}

    def work() -> None:
        started = False
        try:
            WORLD.com_start()
            started = True
            text = _make(exe, hwnd, whole)
        except Exception as e:
            log.warning("making the PDF failed (%s)", e.__class__.__name__)
            text = f"I couldn't make the PDF from {app}."
        finally:
            if started:
                WORLD.com_end()
            _making.release()
        with lock:
            state["text"] = text
            late = state["late"]
            done.set()
        if late and _on and hooks is not None:
            hooks.show(text, status="PDF")

    try:
        threading.Thread(target=work, daemon=True, name="office-pdf").start()
    except Exception:
        _making.release()
        raise
    stopped = getattr(hooks, "cancelled", None)
    until = time.monotonic() + WAIT_S
    while not done.wait(0.05) and time.monotonic() < until and not (stopped is not None and stopped()):
        pass
    with lock:
        if done.is_set():
            return state["text"]
        state["late"] = True
    return f"{app} is still making the PDF. I'll tell you when it's done."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    exe, hwnd = str(a.get("exe") or ""), int(a.get("hwnd") or 0)
    if not _on or exe not in APPS or not hwnd:
        raise ToolError("I can only make a PDF of the Word, Excel or PowerPoint window in front.")
    whole = bool(a.get("whole"))
    return Plan(f"Save as PDF  ·  {APPS[exe][0]}{', whole workbook' if whole else ''}",
                lambda: run(exe, hwnd, whole))
