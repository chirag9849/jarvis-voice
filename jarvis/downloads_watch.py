"""One note when a download is finished (2026-12-25): "tell me when the download finishes",
"download ho jaye to batana". Free: no model, no browser, nothing opened.

A browser writes a download under a name of its own (.crdownload, .part, .tmp) and renames it at the
end. Only after he asks, the Downloads folder is listed every CHECK_S seconds until those files are
done; with no watch no thread runs. A file is followed by Windows' file number, which stays when it
gets another name, so "Unconfirmed 4711.crdownload" is told as "setup.exe".
- Several: each is told when it is done; "tell me when all downloads finish" gives one note at the end.
- Paused: nothing happens to the file, so it is simply watched on, for up to WATCH_S.
- Cancelled: its file is gone twice in a row: he is told that, never that it finished.
- None running: said at once, and nothing is watched.
The note is the box of the other watchers (jarvis.chats): it waits for the end of a game, a
full-screen window, a call or a command. While he is away it goes to his Telegram like every box."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass

log = logging.getLogger("jarvis.downloads")

ACTIONS = frozenset({"download_watch"})
DEFAULTS = {"enabled": True}
CHECK_S = 4.0
WATCH_S = 12 * 3600.0
OLD_S = 24 * 3600.0          # an unfinished file untouched this long was given up, not paused
OLD_TMP_S = 120.0            # .tmp is also what other programs leave behind
MISSES = 2                   # looks without the file before it counts as gone
UNREAD = 5                   # looks at a folder that can't be read
IDLE_S = 30.0                # nothing pressed this long: the note stays up until he is back

NONE = "No download is running in your Downloads folder, so there's nothing to watch."
CANT = "I can't read your Downloads folder."

COMMANDS = [
    {"bucket": "pc", "action": "download_watch", "title": "Tell me when a download is done",
     "say": ["tell me when the download finishes", "tell me when all downloads are done",
             "download ho jaye to batana", "stop watching the downloads"],
     "does": "Watches the downloads that are running now and shows the file's name when it is done. "
             "It also says when one was cancelled.",
     "notes": ["free, no AI", "only the Downloads folder", "for up to 12 hours, and not after a restart"]},
]

_PARTIAL = re.compile(r"\.(?:crdownload|part|tmp)$", re.I)

_on = False
_hooks = None
_lock = threading.Lock()
_stop = threading.Event()
_thread: threading.Thread | None = None
clock = time.time            # tests


@dataclass
class File:
    name: str
    key: object              # Windows' file number; the name on a drive that has none
    size: int
    at: float                # last written


@dataclass
class Load:
    """One download he waits for."""
    key: object
    name: str                # as the browser calls it for now
    since: float
    together: bool           # "all downloads": one note at the end
    before: frozenset        # the finished files that were there when he asked
    missed: int = 0
    end: str = ""            # "done" | "gone" | "late", once it is known
    shown: str = ""          # the finished file's name


_loads: list[Load] = []
_unread = 0
_seen: dict = {}             # finished files that need no second look: {name: (size, time, File)}


# ---- the folder (tests replace it) -------------------------------------------------------

def folder() -> str:
    from types import SimpleNamespace
    from .control_hands import Desk
    return Desk.downloads_dir(SimpleNamespace())


def listing() -> list[File] | None:
    """The files in the folder, None when it can't be read. os.stat, not the folder's own entry:
    only that knows the file number and the time of a file that is still being written."""
    global _seen
    out, seen = [], {}
    try:
        with os.scandir(folder()) as it:
            for e in it:
                try:
                    if not e.is_file():
                        continue
                    quick = e.stat()             # free: it came with the folder's list
                    old = _seen.get(e.name)
                    if old is None or old[:2] != (quick.st_size, quick.st_mtime_ns) or _PARTIAL.search(e.name):
                        st = os.stat(e.path)
                        old = (quick.st_size, quick.st_mtime_ns,
                               File(e.name, st.st_ino or e.name, st.st_size, st.st_mtime))
                    seen[e.name] = old
                    out.append(old[2])
                except OSError:
                    continue                     # renamed or deleted this moment
    except OSError as e:
        log.info("downloads: the folder can't be read (%s)", type(e).__name__)
        return None
    _seen = seen
    return out


def _running(files: list[File], now: float) -> list[File]:
    return [f for f in files if _PARTIAL.search(f.name) and
            now - f.at < (OLD_TMP_S if f.name.lower().endswith(".tmp") else OLD_S)]


def _called(name: str) -> str:
    """The name for the box, "" when the browser hasn't given it one yet."""
    from . import titlemask
    plain = _PARTIAL.sub("", name)
    return "" if plain != name and (re.match(r"unconfirmed \d+", plain, re.I) or "." not in plain) else \
        titlemask.shown(plain)


# ---- the watch ---------------------------------------------------------------------------

def watch(together: bool = False) -> str:
    files, now = listing(), clock()
    if files is None:
        return CANT
    running = _running(files, now)
    if not running:
        return NONE
    whole = frozenset(f.name for f in files if not _PARTIAL.search(f.name))
    with _lock:
        _loads[:] = [Load(f.key, f.name, now, together, whole) for f in running]
    _start()
    names = [n for n in (_called(f.name) for f in running) if n]
    if len(running) == 1:
        return f"I'll tell you when {names[0] if names else 'the download'} is done."
    which = f" ({', '.join(names)})" if len(names) == len(running) else ""
    return f"I'll tell you when {'all' if together else 'each of the'} {len(running)} downloads{which} " \
           f"{'are' if together else 'is'} done."


def unwatch() -> str:
    with _lock:
        n = len(_loads)
        _loads.clear()
    _stop.set()
    return "OK, I won't tell you about the download" + ("s." if n > 1 else ".") if n else \
        "I wasn't watching any download."


def _look(files: list[File], now: float) -> None:
    """What became of each download."""
    by_key = {f.key: f for f in files}
    names = {f.name: f for f in files}
    for d in _loads:
        if d.end:
            continue
        f = by_key.get(d.key)
        if f is None and d.name in names:        # the browser began the same file anew
            f = names[d.name]
            d.key = f.key
        if f is None:
            # Finished as a new file under the expected name (a copy, not a rename).
            plain = _PARTIAL.sub("", d.name)
            if plain in names and plain not in d.before and names[plain].size > 0:
                f = names[plain]
        if f is None:
            d.missed += 1
            if d.missed >= MISSES:
                d.end = "gone"
        elif _PARTIAL.search(f.name):
            d.missed, d.name = 0, f.name
            if now - d.since >= WATCH_S:
                d.end = "late"
        else:
            d.end, d.shown = "done", _called(f.name)


def _news(ended: list[Load], left: int) -> str:
    out = []
    done = [d.shown for d in ended if d.end == "done"]
    if done:
        out.append(f"{done[0]} is downloaded." if len(done) == 1 else
                   f"{len(done)} downloads are done: {', '.join(done)}.")
    for end, says in (("gone", "stopped before the end: its file is gone (cancelled or moved)."),
                      ("late", f"is not done after {WATCH_S / 3600:.0f} hours, so I stopped watching it.")):
        for d in ended:
            if d.end == end:
                name = _called(d.name)
                out.append(f"The download {name + ' ' if name else ''}{says}")
    if left:
        out.append(f"{left} still running.")
    return " ".join(out)


def tick() -> bool:
    """One look at the folder; shows what may show now. False: nothing is left to watch."""
    global _unread
    files, now, text = listing(), clock(), ""
    with _lock:
        if files is None:
            _unread += 1
            if _unread >= UNREAD and _loads:
                _loads.clear()
                text = CANT + " I stopped watching the download."
        else:
            _unread = 0
            _look(files, now)
    if not text:
        with _lock:
            asked = list(_loads)
        ended = [d for d in asked if d.end]
        if any(not d.end and d.together for d in asked):
            ended = []
        if not ended or _in_the_way():
            return bool(asked)
        with _lock:
            ended = [d for d in ended if d in _loads]     # "stop watching" came first
            _loads[:] = [d for d in _loads if d not in ended]
            left = len(_loads)
        text = _news(ended, left) if ended else ""
    if text:
        log.info("downloads: one note shown")
        _show(text)
    with _lock:
        return bool(_loads)


def _away() -> bool:
    try:
        return bool(_hooks.app.is_away())
    except Exception:
        return False


def _in_the_way() -> bool:
    """A command in progress, or (while he is here) a game, a full-screen window or a call."""
    from .chats import _full_screen
    app = getattr(_hooks, "app", None)
    pcs = getattr(getattr(app, "listener", None), "pc_sound", None)
    checks = [getattr(_hooks, "busy", None)]
    if not _away():
        checks += [getattr(_hooks, "is_gaming", None), getattr(pcs, "call_app", None),
                   getattr(pcs, "mic_taken", None), _full_screen]
    for check in checks:
        try:
            if check is not None and check():
                return True
        except Exception as e:
            log.debug("downloads: a check failed (%s)", type(e).__name__)
    return False


def _show(text: str) -> None:
    try:
        from .idlereplay import idle_input_seconds
        here = idle_input_seconds() < IDLE_S
    except Exception:
        here = True
    if here:                                     # his next key would close a held box at once
        _hooks.show(text, status="Downloads", hold_s=12.0)
    else:
        _hooks.show_until_input(text, status="Downloads")


def _loop(stop: threading.Event) -> None:
    while not stop.wait(CHECK_S):
        try:
            if not tick():
                with _lock:
                    if not _loads:               # none was added meanwhile
                        stop.set()
        except Exception as e:
            log.warning("downloads: a check failed (%s)", type(e).__name__)


def _start() -> None:
    global _thread, _stop
    with _lock:
        if _hooks is None or not _loads or _thread is not None and _thread.is_alive() and not _stop.is_set():
            return
        _stop = threading.Event()
        _thread = threading.Thread(target=_loop, args=(_stop,), daemon=True, name="jarvis-downloads")
        _thread.start()


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|please|jarvis|okay|ok|hey|just|and) )*"
_TELL = r"(?:tell|notify|alert|inform|ping|let) me(?: know)?"
_WHEN = r"(?:when|once|as soon as|after)"
_DL = r"(?P<all>all (?:of )?(?:(?:the|my|these) )?|both (?:(?:the|my) )?)?(?:(?:the|my|this|that|these|those) )?downloads?"
_END = r"(?:'s| is| are| has| have|s)?(?: been)?(?: all)? (?:done|finished|finishes|finish|completed|completes|complete|over|ends|end)"
_IT = r"(?:it|this|that|(?:the|this|that|my) (?:file|movie|video|game|app|setup|installer))"
_EVENT = (rf"(?:{_DL}{_END}(?: downloading)?|{_IT} (?:finishes|is done|is finished|has finished|completes) downloading|"
          rf"{_IT}(?:'s| is| has)(?: been)?(?: fully| completely)? downloaded)")
_HI_END = (r"(?:(?:khatam |khatm |poora |pura |complete |finish |done )?ho (?:jaye|jaaye|jae|jaae|jay|jaega|jayega|jaayega))")
_HI_SAY = r"(?:batana|bata dena|bata do|batao|bolna|bol dena|bol do)"
_WATCH = [re.compile(rf"{_POL}(?:{p})(?: (?:please|jarvis))*") for p in (
    rf"{_TELL} {_WHEN} {_EVENT}",
    rf"{_WHEN} {_EVENT} {_TELL}",
    rf"(?:mujhe )?(?:jab )?(?:ye |yeh |mera |mere )?(?P<all>(?:sab|saare|sare) )?downloads? {_HI_END}(?: (?:to|toh|tab))?"
    rf"(?: mujhe)? {_HI_SAY}",
)]
_UNWATCH = re.compile(
    rf"{_POL}(?:(?:stop|don't|do not|no need to) (?:telling|tell|notifying|notify|watching|watch|tracking|track)(?: me)?"
    r"(?: (?:about|when|for|on))?|(?:never ?mind|forget(?: about)?)) "
    r"(?:(?:the|my|this|that|these|those|all) )*downloads?(?: (?:is|are) (?:done|finished)| finish(?:es)?)?(?: any ?more)?")


def _one(text: str) -> dict | None:
    from .commands import normalize
    t = normalize((text or "").replace("’", "'"))
    if _UNWATCH.fullmatch(t):
        return {"do": "stop"}
    for rx in _WATCH:
        m = rx.fullmatch(t)
        if m:
            return {"do": "watch", "all": bool(m.groupdict().get("all"))}
    return None


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule)."""
    if not _on:
        return None
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip():
        other = _one(alt)
        if other is None:
            return ("download_watch", got) if re.search(r"\bdownload", alt.lower()) else None
        if other["do"] != got["do"]:
            return False
    return "download_watch", got


def asks(text: str):
    return match(text)


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    if a.get("do") == "watch":
        return Plan("Downloads  ·  tell you when it is done", lambda: watch(bool(a.get("all"))))
    if a.get("do") == "stop":
        return Plan("Downloads  ·  stop watching", unwatch)
    raise ToolError("Say \"tell me when the download finishes\".")


# ---- on and off --------------------------------------------------------------------------

def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks


def stop() -> None:
    """Shut down (a design rule): the watching ends, and nothing is remembered."""
    global _on, _hooks, _unread
    _on, _hooks, _unread = False, None, 0
    _stop.set()
    _seen.clear()
    with _lock:
        _loads.clear()
