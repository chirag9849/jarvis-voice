"""Second Brain: the owner's companion app, started, stopped and fed by Jarvis.

Design note: "whenever I say that activate my second brain to Jarvis, it will open
...", "there should be a voice mode also ... whatever I say to Jarvis while we are
running this gets also fed to you", "The shutdown thing is good" (Jarvis's "shut down"
closes it too).

Second Brain is a separate app with its own folder and venv (`[second_brain] dir`).
Jarvis never imports it. The contract, from its side (secondbrain/winapi.py there):
- it holds the named mutex `Local\\SecondBrainRunning` while it runs (one copy only);
- it closes cleanly when the named manual-reset event `Local\\SecondBrainStop` is set
  (it creates the event, so if the event can't be opened it isn't running);
- it reads new lines appended to `data\\heard.jsonl` (UTF-8, one JSON object per line):
  {"t", "kind": "heard", "text"} context only; {"t", "kind": "ask", "text"} a question it
  answers in its panel; {"t", "kind": "do", "which"} carry out the suggestion on the
  newest card with an Implement button (0) or card number 1, 2, 3; and the panel's
  buttons by voice (2026-11-19 ~15:43), {"t", "kind": <action>, "text"} with kind one of
  pause, resume, search, clear, bring_back, show_me, open_note (text: the words to
  search for, "" for the others). Added 2026-11-20 (owner: "Build the hey jarvis note
  this thing ... day and week in review, and presenter mode and model tour"): note (text:
  his words, "" = note what is on screen), review (text "day" or "week"), tour (""),
  presenter (text "on", "off" or "" to switch).

Off until `enable(cfg)` (app._startup, real starts only), like jarvis.spend and
jarvis.vocab: tests and dry runs never see the real Second Brain, its mutex, its event or
its heard file unless a test enables it with fakes. Nothing here raises to the caller:
a failure is logged and reported as False / a sentence for the box.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import re
import subprocess
import threading
import time
from pathlib import Path

from . import titlemask

log = logging.getLogger("jarvis")

MUTEX_NAME = "Local\\SecondBrainRunning"
STOP_EVENT = "Local\\SecondBrainStop"
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002
ERROR_ACCESS_DENIED = 5

# Process creation: no console, its own process group, and out of any job Jarvis is in,
# so it outlives a Jarvis crash (Jarvis's own kill-on-close job only holds llama-server).
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

RUNNING_CACHE_S = 1.5    # is_running() is asked on every command (the feed): cached
NOT_ON = "Second Brain isn't on. Say 'activate second brain' first."
OFF_IN_SETTINGS = "Second Brain is turned off in Jarvis's settings."
# second_brain_control (design note, "Build voice commands"): the panel's
# buttons by voice. Its line's kind is the action itself.
CONTROL = "second_brain_control"
CONTROL_ACTIONS = ("pause", "resume", "search", "clear", "bring_back", "show_me",
                   "open_note",
                   # 2026-11-20 (owner: "Build the hey jarvis note this thing ... day and
                   # week in review, and presenter mode and model tour").
                   "note", "review", "tour", "presenter")
ASK_SEARCH = "What should I search your notes for?"
TOOLS = ("start_second_brain", "stop_second_brain", "second_brain_ask", "second_brain_do",
         CONTROL)

_cfg: dict | None = None
_lock = threading.Lock()          # the running cache
_write_lock = threading.Lock()    # one heard line at a time
_cache: tuple[float, bool] | None = None
_k32 = None

# Seams for tests (never the real process, mutex, event or clock in a test).
popen = subprocess.Popen
clock = time.monotonic


def _kernel32():
    global _k32
    if _k32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenMutexW.restype = wt.HANDLE
        k.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
        k.OpenEventW.restype = wt.HANDLE
        k.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
        k.SetEvent.restype = wt.BOOL
        k.SetEvent.argtypes = [wt.HANDLE]
        k.CloseHandle.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        _k32 = k
    return _k32


def _mutex_exists() -> bool:
    """Does Second Brain hold its mutex? OpenMutex, not CreateMutex: a probe that
    created the mutex for a moment could make a Second Brain starting at that instant
    think another copy runs and close itself."""
    k = _kernel32()
    ctypes.set_last_error(0)
    h = k.OpenMutexW(SYNCHRONIZE, False, MUTEX_NAME)
    if h:
        if not k.CloseHandle(h):
            log.debug("second brain: CloseHandle failed (error %d)", ctypes.get_last_error())
        return True
    # Access denied still means it exists; "not found" (2) means it isn't running.
    return ctypes.get_last_error() == ERROR_ACCESS_DENIED


def _set_stop_event() -> bool:
    """Set Second Brain's stop event. False if it can't be opened (not running)."""
    k = _kernel32()
    h = k.OpenEventW(EVENT_MODIFY_STATE, False, STOP_EVENT)
    if not h:
        return False
    ok = bool(k.SetEvent(h))
    if not ok:
        log.warning("second brain: SetEvent failed (error %d)", ctypes.get_last_error())
    k.CloseHandle(h)
    return ok


# ---- settings -------------------------------------------------------------------------

def enable(cfg: dict | None) -> None:
    """Switch the link on with config's [second_brain] (app._startup, real starts only)."""
    global _cfg, _cache
    _cfg = dict(cfg or {})
    _cache = None
    log.info("second brain: %s (%s)", "on" if enabled() else "off in config",
             _cfg.get("dir", "no folder set"))


def disable() -> None:
    global _cfg, _cache
    _cfg, _cache = None, None


def enabled() -> bool:
    return bool(_cfg) and bool(_cfg.get("enabled", True)) and bool(_cfg.get("dir"))


def folder() -> Path:
    return Path(str((_cfg or {}).get("dir", "")))


def command() -> list[str]:
    """The fixed start command: its venv's pythonw, -m secondbrain."""
    c = _cfg or {}
    exe = folder() / str(c.get("pythonw", r".venv\Scripts\pythonw.exe"))
    return [str(exe), "-m", str(c.get("module", "secondbrain"))]


def heard_file() -> Path:
    return folder() / str((_cfg or {}).get("heard_file", r"data\heard.jsonl"))


# ---- running or not ---------------------------------------------------------------------

def is_running(fresh: bool = False) -> bool:
    """Is Second Brain running? Cached for RUNNING_CACHE_S (the feed asks on every
    command); fresh=True asks Windows now. False when the link is off. Never raises."""
    global _cache
    if not enabled():
        return False
    now = clock()
    with _lock:
        if not fresh and _cache is not None and now - _cache[0] < RUNNING_CACHE_S:
            return _cache[1]
    try:
        up = bool(_mutex_exists())
    except Exception:
        log.warning("second brain: couldn't check whether it runs", exc_info=True)
        up = False
    with _lock:
        _cache = (now, up)
    return up


def _forget() -> None:
    global _cache
    with _lock:
        _cache = None


def start() -> str:
    """Start Second Brain (detached, no console, its own folder as the working folder).
    Returns the sentence for the box. Never starts a second copy."""
    if not enabled():
        return OFF_IN_SETTINGS
    if is_running(fresh=True):
        return "Second Brain is already on."
    cmd, cwd = command(), folder()
    if not Path(cmd[0]).is_file() or not cwd.is_dir():
        log.warning("second brain: not found (%s in %s)", cmd[0], cwd)
        return f"I couldn't find Second Brain in {cwd}."
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        try:
            popen(cmd, cwd=str(cwd), creationflags=flags | CREATE_BREAKAWAY_FROM_JOB,
                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True)
        except PermissionError:
            # A job that doesn't allow breaking away (access denied): start it plainly.
            log.info("second brain: can't leave the job; starting it without breakaway")
            popen(cmd, cwd=str(cwd), creationflags=flags,
                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True)
    except Exception:
        log.exception("second brain: couldn't start it")
        return "I couldn't start Second Brain."
    _forget()
    log.info("second brain: started %s", cmd)
    return "Starting Second Brain."


def stop() -> bool:
    """Ask Second Brain to close (sets its stop event and moves on; never waits).
    False if it isn't running or the link is off. Never raises."""
    if not enabled():
        return False
    try:
        ok = _set_stop_event()
    except Exception:
        log.warning("second brain: couldn't ask it to close", exc_info=True)
        ok = False
    _forget()
    if ok:
        log.info("second brain: asked it to close")
    return ok


# ---- what Jarvis hears ------------------------------------------------------------------

def line(kind: str, text: str = "", which: int = 0) -> str:
    """One heard.jsonl line (with its newline). Time from the PC clock. Every kind but
    "do" carries "text" ("" when there is none: pause, clear, ...)."""
    row: dict = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind}
    if kind == "do":
        row["which"] = max(0, int(which or 0))
    else:
        row["text"] = " ".join(str(text or "").split())
    return json.dumps(row, ensure_ascii=False) + "\n"


def tell(kind: str, text: str = "", which: int = 0) -> bool:
    """Append one line to Second Brain's heard file, only while it runs. One write call
    per line, append mode, UTF-8. Never creates its folder. Never raises: False when the
    link is off, it isn't running, or the write failed (logged)."""
    try:
        if not enabled() or not is_running():
            return False
        path = heard_file()
        if not path.parent.is_dir():
            log.warning("second brain: no folder for its heard file (%s)", path.parent)
            return False
        # What he dictates for a note is his to keep; what is only fed on stays without its codes.
        data = line(kind, text if kind == "note" else titlemask.said(str(text or "")), which)
        with _write_lock:
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write(data)
        return True
    except Exception:
        log.warning("second brain: couldn't write to its heard file", exc_info=True)
        return False


def feed(text: str) -> bool:
    """The app's one call per command it acts on (owner's rule: what he says to Jarvis
    while Second Brain runs is fed to it). Costs nothing when Second Brain isn't running
    (a cached check, no file, no thread); otherwise the write runs on its own short
    thread, off the command path. True when a write was started."""
    if not text or not str(text).strip() or not enabled() or not is_running():
        return False
    threading.Thread(target=tell, args=("heard", str(text)), daemon=True,
                     name="second-brain-feed").start()
    return True


# ---- reading his words ------------------------------------------------------------------
# Pure text rules (no Windows calls), used by brain.sanity_check: a dedicated Second
# Brain action wins over jarvis_shutdown, open_app and the screen agent's "close an app".

_SB = r"(?:second|2nd)[\s-]*(?:brain|brian|brane)s?\b|\bsecondbrain\b"
SB_RE = re.compile(r"\b(?:" + _SB + r")")
_THE_SB = r"(?:(?:the|my|your)\s+)?(?:" + _SB + r")"
# "the Second Brain folder / code / project": the app's files, not the app.
_NOT_APP = r"(?!\s+(?:folder|folders|file|files|code|project|repo|notes?\s+folder|directory)\b)"
_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|a|he)\s+)?jarvis\b[\s,.!:-]*")
_OFF = (r"(?:close|stop|turn\s+off|switch\s+off|shut\s*down|shut\s+off|shut|deactivate|"
        r"disable|quit|exit|kill|end|power\s+off|band\s+(?:karo|kar\s*do|kardo))")
_ON = (r"(?:activate|reactivate|start|restart|open|launch|run|turn\s+on|switch\s+on|"
       r"power\s+on|enable|wake\s+up|boot(?:\s+up)?|bring\s+up|fire\s+up|kholo|"
       r"chalu\s+(?:karo|kar\s*do|kardo))")


# Carrying out a suggestion: "implement" (only Second Brain implements), or doing /
# applying "the suggestion". A bare "do it" / "play it" keeps its old meaning.
_IMPLEMENT = re.compile(r"\bimplement(?:s|ed|ing)?\b|\b(?:do|apply|use|accept|carry\s+out|"
                        r"go\s+with|execute)\s+(?:(?:that|this|the|your|its|his)\s+)?"
                        r"(?:(?:first|second|third|fourth|fifth|last|latest|newest)\s+)?"
                        r"suggestion\b")
# Doing things when Second Brain is named: "second brain do it", "second brain apply that".
_DO_WITH_SB = re.compile(r"\b(?:do\s+(?:it|that|this)|apply\s+(?:it|that|this)|go\s+ahead|"
                         r"carry\s+(?:it|that)\s+out|make\s+(?:that|the|this)\s+change|"
                         r"kar\s*do|karo)\b")
_ORD = {"first": 1, "1st": 1, "one": 1, "1": 1, "second": 2, "2nd": 2, "two": 2, "2": 2,
        "third": 3, "3rd": 3, "three": 3, "3": 3, "fourth": 4, "4th": 4, "four": 4, "4": 4,
        "fifth": 5, "5th": 5, "five": 5, "5": 5}
_ORD_WORD = r"(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)"
_NUM_WORD = r"(one|two|three|four|five|[1-5])"
_WHICH = re.compile(rf"\b{_ORD_WORD}\s+(?:one|suggestion|card|idea|thing|option)\b"
                    rf"|\b(?:number|no|card|suggestion|option)\.?\s*{_NUM_WORD}\b")
_ASK_LEAD = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|will\s+you|go|just|now|and)\s+)*"
    r"(?:ask|tell)\s+" + _THE_SB + r"[\s,:;-]*(?:(?:to|that)\s+)?", re.I)
_SB_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|yo|so)\s+)?" + _THE_SB + r"[\s,:;!.-]*", re.I)
# "..., second brain": a comma before it (said to it), not "I'm building a second brain".
_SB_TAIL = re.compile(r"\s*[,;:-]\s*(?:(?:hey|ok|okay)\s+)?" + _THE_SB + r"\s*(?P<p>[.?!]*)\s*$",
                      re.I)


def _plain(text: str) -> str:
    low = " ".join(str(text or "").lower().replace("’", "'").split())
    return _LEAD.sub("", low).strip()


def mentions(text: str) -> bool:
    """Do the words name Second Brain (as speech-to-text writes it)?"""
    return bool(SB_RE.search(_plain(text)))


def strip_address(text: str) -> str:
    """His words without the address: "ask second brain what's wrong with this model" ->
    "what's wrong with this model"; "second brain, how should I phrase this email" -> "how
    should I phrase this email"; "tell second brain the WACC is 10.5 percent" -> "the WACC
    is 10.5 percent". The rest is his, word for word (case kept)."""
    s = " ".join(str(text or "").replace("’", "'").split())
    s = re.sub(r"^(?:(?:hey|hi|ok|okay|a|he)\s+)?jarvis\b[\s,.!:-]*", "", s, flags=re.I)
    for rx in (_ASK_LEAD, _SB_LEAD):
        m = rx.match(s)
        if m:
            s = s[m.end():]
            break
    m = _SB_TAIL.search(s)
    if m and m.start() > 0:
        s = s[:m.start()] + (m.group("p") or "")
    return s.strip(" ,;:-")


# ---- the panel's buttons by voice (design note: "Build voice commands") -----
# second_brain_control {action, text}. Fires only when he clearly talks to Second Brain:
# its name with the button's words ("second brain, pause", "pause second brain", "clear
# the second brain panel"), or, for a search only, "my notes" / "what I've read" ("search
# my notes for terminal growth"). The whole sentence must be the command (fullmatch), so
# a bare "pause" (media), "search for X" / "google X" (web), "clear" (timers, clipboard,
# tasks), "show me X" or "open X" never reaches it. A miss beats a wrong fire.

_T = "sbrain"     # stands for "(the / my) second brain('s) (panel / app / cards / notes)"
_SB_NOUN = re.compile(r"\b(?:(?:the|my|your)\s+)?(?:" + _SB + r")(?:'s)?"
                      r"(?:\s+(?:panel|app|window|cards|notes))?\b", re.I)
_POL = (r"(?:(?:please|pls|can\s+you|could\s+you|would\s+you|will\s+you|just|now|ok|okay|"
        r"and|so|hey|yo)\s+)*")
_POL_LEAD = re.compile("^" + _POL, re.I)
_END_RX = re.compile(r"(?:\s+(?:please|pls|now|right\s+now|for\s+me|thanks|thank\s+you))+$",
                     re.I)
_TELL_LEAD = re.compile(rf"^(?:ask|tell)\s+{_T}\s+(?:to\s+)?", re.I)
_WHILE = r"(?:\s+(?:for\s+now|for\s+(?:a\s+)?(?:bit|while|minute|moment|sec|few\s+minutes)))?"
_SCREEN = r"(?:\s+(?:at\s+)?(?:my|the|this)\s+screens?)?"
_NOTES = (r"(?:(?:my|the)\s+notes|what\s+i(?:'ve|\s+have)\s+read|(?:my|the)\s+reading|"
          r"the\s+articles\s+i(?:'ve|\s+have)?\s+read)")


# Never a web / app search, even when said to Second Brain.
_Q = (r"(?!(?:the\s+)?(?:web|internet|net|google|online|youtube|amazon|spotify|netflix)\b)"
      r"(?P<q>.+?)")
_SEARCH_V = r"(?:search|look\s+up|look\s+for|look\s+through|go\s+through|check|find)"
_CARDS = (r"(?:(?:all\s+(?:of\s+)?)?(?:the\s+|your\s+|my\s+|these\s+|those\s+)?"
          r"(?:cards|suggestions|panel|pointers|tips))")
_THEM = (r"(?:it|them|that|those|everything|it\s+all|"
         r"(?:the\s+|my\s+|your\s+)?(?:cards?|suggestions?|panel))")
_NEWEST = (r"(?:(?:the\s+|your\s+)?(?:newest|latest|last|new|top|current)\s+"
           r"(?:one|suggestion|card|tip|pointer)|(?:the|your|this|that)\s+(?:suggestion|tip|"
           r"pointer))")
_NOTE = (r"(?:the\s+|that\s+|this\s+|its\s+|your\s+|my\s+)?(?:(?:newest|latest|last|new)\s+)?"
         r"note")


def _said_to(core: str) -> list[str]:
    """Said to it: "sbrain <core>" or "<core> sbrain"."""
    return [rf"{_T}\s+{_POL}(?:{core})", rf"(?:{core})\s+{_T}"]


_CONTROL_FORMS: list[tuple[str, list[str]]] = [
    ("open_note",
     _said_to(rf"(?:open|show\s+me|pull\s+up)(?:\s+up)?\s+{_NOTE}(?:\s+(?:for|behind|on|from|"
              rf"of)\s+(?:it|that|this|{_NEWEST}|(?:the|that|this)\s+card))?")
     + [rf"{_POL}(?:open|pull\s+up)(?:\s+up)?\s+{_T}\s+(?:(?:newest|latest|last)\s+)?note",
        rf"{_POL}(?:open|pull\s+up)(?:\s+up)?\s+{_NOTE}\s+(?:from|in|on|behind)\s+{_T}"
        rf"(?:\s+(?:card|suggestion))?"]),
    ("show_me",
     _said_to(rf"show\s+me(?:\s+(?:it|that|this|where|where\s+it\s+is|{_NEWEST}))?"
              rf"(?:\s+on\s+(?:my|the)\s+screen)?"
              rf"|point(?:\s+it\s+out)?(?:\s+(?:at|to)\s+(?:it|that|this|{_NEWEST}))?"
              rf"|where\s+is\s+(?:it|that)"
              rf"|show\s+(?:it|that)(?:\s+to\s+me)?(?:\s+on\s+(?:my|the)\s+screen)?")
     + [rf"{_POL}show\s+me\s+{_T}\s+(?:(?:newest|latest|last|new)\s+)?(?:suggestion|card|tip)"]),
    ("search",
     [rf"{_T}\s+{_POL}(?:search|look\s+up)(?:\s+(?:in\s+|through\s+)?(?:{_NOTES}|notes))?"
      rf"(?:\s+(?:for|about|on))?\s+{_Q}",
      rf"{_POL}(?:search|look\s+up)\s+(?:in\s+|through\s+)?{_T}(?:\s+(?:for|about|on))?\s+{_Q}",
      rf"{_POL}{_SEARCH_V}\s+(?:in\s+|through\s+)?{_NOTES}(?:\s+(?:for|about|on))?\s+{_Q}",
      rf"{_POL}(?:search(?:\s+for)?|look\s+up|look\s+for|find)\s+{_Q}\s+in\s+"
      rf"(?:{_NOTES}|{_T})",
      rf"{_POL}(?:search(?:\s+for)?|look\s+up)\s+{_Q}\s+{_T}",
      rf"what\s+(?:have\s+i|did\s+i)\s+read\s+(?:about|on)\s+{_Q}",
      rf"(?:did|have)\s+i\s+read\s+(?:anything|something)\s+(?:about|on)\s+{_Q}"]),
    ("search_empty",
     [rf"{_T}\s+{_POL}search(?:\s+(?:my\s+)?notes)?", rf"{_POL}search\s+(?:{_T}|{_NOTES})"]),
    ("clear",
     _said_to(rf"(?:clear|clean|wipe|empty)(?:\s+(?:out|up))?(?:\s+(?:it|everything|all|"
              rf"{_CARDS}))?(?:\s+(?:out|up))?"
              rf"|(?:remove|dismiss)\s+(?:all|everything|every\s+card|{_CARDS})")
     + [rf"{_POL}(?:clear|clean|wipe|empty)(?:\s+(?:out|up))?\s+(?:(?:all\s+)?(?:the\s+)?"
        rf"(?:cards|suggestions)\s+(?:on|in|from|of)\s+)?{_T}(?:\s+(?:out|up))?"]),
    ("bring_back",
     _said_to(rf"(?:bring|put|get)\s+{_THEM}\s+back(?:\s+again)?"
              rf"|(?:bring|get|put)\s+back(?:\s+{_THEM})?"
              rf"|undo(?:\s+(?:it|that|this|the\s+clear|clear|clearing|the\s+removal|"
              rf"the\s+last\s+one))?"
              rf"|restore(?:\s+{_THEM})?|un-?clear(?:\s+(?:it|that))?")
     + [rf"{_POL}(?:bring|get)\s+back\s+{_T}", rf"{_POL}(?:undo|restore)\s+{_T}"]),
    ("pause",
     _said_to(rf"(?:pause|stop\s+watching|stop\s+looking|take\s+a\s+break)(?:\s+(?:it|"
              rf"yourself|watching|looking))?{_SCREEN}{_WHILE}")
     + [rf"{_POL}pause\s+{_T}(?:\s+watching)?{_WHILE}"]),
    ("resume",
     _said_to(rf"(?:resume|unpause|un-pause|(?:start|keep|continue|go\s+back\s+to)\s+"
              rf"(?:watching|looking)|watch\s+again)(?:\s+(?:it|watching|looking))?{_SCREEN}"
              rf"(?:\s+again)?")
     + [rf"{_POL}(?:resume|unpause)\s+{_T}(?:\s+watching)?(?:\s+again)?"]),
]
_CONTROL_RX = [(action, re.compile(p, re.I)) for action, forms in _CONTROL_FORMS
               for p in forms]


_BARE_Q = {"it", "that", "this", "them", "something", "anything", "stuff", "things", "notes",
           "my notes", "for", "about", "on"}


# "... on Google / YouTube": a web or app search after all (not his notes).
_WEB_TAIL = re.compile(r"\b(?:on|in|from)\s+(?:the\s+)?(?:web|internet|google|youtube|amazon|"
                       r"spotify|netflix|online)$|\bonline$", re.I)


def _control_text(text: str) -> str:
    """His words for the control forms: case kept, "Hey Jarvis" and polite edges off,
    punctuation between words out, every way of naming Second Brain made one token."""
    s = " ".join(str(text or "").replace("’", "'").split())
    s = re.sub(r"^(?:(?:hey|hi|ok|okay|a|he)\s+)?jarvis\b[\s,.!:-]*", "", s, flags=re.I)
    s = _SB_NOUN.sub(f" {_T} ", s)
    s = re.sub(r"[,;:!?\"]+|\.(?=\s|$)|\s-\s", " ", s)
    s = " ".join(s.split())
    s = _POL_LEAD.sub("", s)
    s = _TELL_LEAD.sub(f"{_T} ", s)
    return _END_RX.sub("", s).strip()


def _query(q: str) -> str:
    """The words to search for: his, with Second Brain's name put back."""
    q = re.sub(rf"\b{_T}\b", "Second Brain", " ".join(str(q or "").split()), flags=re.I)
    q = q.strip(" '\"")
    return "" if q.lower() in _BARE_Q else q


# ---- "Hey Jarvis, note this" (design note: "Build the hey jarvis note this thing") --
# A note for Second Brain: his words exactly (case and punctuation kept), and Second
# Brain attaches what is on his screen. Unnamed ("note this", "note that the WACC is
# 10.5", "make a note: ...") only while Second Brain runs; with Second Brain named
# ("second brain, note this", "note this in second brain") always. Never Jarvis's own
# features: "remember ..." stays remember; a task or reminder ("note down a task ...",
# "make a note to call Mom") stays add_task; a password or code is refused (brain).
_NOTE_VERB = re.compile(
    r"^(?:(?:make|take|add|leave|write)\s+(?:me\s+)?(?:a\s+)?(?:quick\s+|short\s+)?note"
    r"|(?:note|jot)\s+(?:it|this|that)\s+down|(?:note|jot)\s+down"
    r"|write\s+(?:it|this|that)\s+down|note|jot)\b(?P<rest>.*)$", re.I | re.S)
_NOTE_INTO = re.compile(
    r"^(?:save|add|put|send|keep)\s+(?:it|this|that)\s+(?:to|in|into|on)\s+"
    r"(?:(?:my|the)\s+notes\b|" + _THE_SB + r"(?:'s)?(?:\s+notes)?)(?P<rest>.*)$", re.I | re.S)
_NOTE_TAIL = re.compile(r"(?:\s*[,;:-]?\s*(?:(?:in|to|into|on|for|with)\s+)?" + _THE_SB +
                        r"(?:'s)?(?:\s+notes)?|\s+(?:in|to|into)\s+(?:my|the)\s+notes"
                        r"|\s+(?:for\s+me|please|pls|thanks|thank\s+you))+\s*[.!]*\s*$", re.I)
_NOTE_THIS = re.compile(r"^\s*(?:of\s+)?(?:it|this|that)(?:\s+down)?(?:\s*[,.:;!?-]+\s*|\s*$)",
                        re.I)
_NOTE_THAT = re.compile(r"^\s*(?:that|of)\s+", re.I)
_NOT_A_NOTE = re.compile(r"\b(?:tasks?|to-?dos?|to\s+do\s+list|reminders?|remind|calendar|"
                         r"alarms?|timers?)\b", re.I)
_TO_DO = re.compile(r"^\W*to\s+(?!self\b)", re.I)       # "make a note to call Mom": a task
_JARVIS_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|a|he)\s+)?jarvis\b[\s,.!:-]*", re.I)


def note_parts(text: str) -> tuple[bool, str] | None:
    """(Second Brain named, his words) when the whole sentence asks for a note, else
    None. His words keep their case; "" means note what is on screen."""
    s = _JARVIS_LEAD.sub("", " ".join(str(text or "").replace("’", "'").split()))
    named = bool(SB_RE.search(_plain(s)))
    for rx in (_ASK_LEAD, _SB_LEAD):
        m = rx.match(s)
        if m:
            s = s[m.end():]
            break
    s = _POL_LEAD.sub("", s)
    m = _NOTE_INTO.match(s) or _NOTE_VERB.match(s)
    if not m:
        return None
    rest = _NOTE_TAIL.sub("", m.group("rest"))
    if _TO_DO.match(rest) or _NOT_A_NOTE.search(rest):
        return None
    rest = _NOTE_THIS.sub("", rest, count=1)
    rest = _NOTE_THAT.sub("", rest, count=1)
    return named, rest.lstrip(" ,.:;-").rstrip(" ,;:-")


# Day / week in review, the model tour, presenter mode (2026-11-20). Whole-sentence
# forms on _control_text (Second Brain written "sbrain"); a plain "review" ("review this
# email") or "presenter" ("who is the presenter") never matches.
_SBX = rf"(?:\s+(?:in|on|for|from|with)\s+{_T}|\s+{_T})?"      # "... in second brain"
_SBP = rf"(?:{_T}\s+{_POL})?"                                   # "second brain, ..."
_REVIEW_FORMS = [
    rf"(?:(?:show|give|get|bring\s+up|pull\s+up|open|start|do|run|let's\s+do|lets\s+do)\s+"
    rf"(?:me\s+|us\s+)?)?(?:my\s+|the\s+|a\s+|this\s+|today's\s+)?(?P<p>day|week)\s+in\s+review",
    rf"(?:review|recap|sum\s+up|summari[sz]e)\s+(?:my\s+|the\s+|this\s+)?(?P<p>day|week|today)"
    rf"(?:\s+so\s+far)?",
    rf"(?:(?:show|give|get|open|start|do|run)\s+(?:me\s+|us\s+)?)?(?:my\s+|the\s+|a\s+)?"
    rf"(?P<p>daily|weekly)\s+(?:review|recap)",
]
_MODEL = (r"(?:the|this|my|our)\s+(?:(?:excel|dcf|financial|valuation|lbo|three\s+statement)\s+)?"
          r"(?:model|workbook|spreadsheet)")
_WHO = (r"(?:them|us|me|everyone|everybody|him|her|the\s+(?:team|room|client|clients|panel|"
        r"class|group|audience))")
_TOUR_FORMS = [
    rf"(?:start|begin|run|do|give|launch|open|play|kick\s+off|let's\s+do|lets\s+do)\s+"
    rf"(?:(?:me|us|them)\s+)?(?:the\s+|a\s+)?model\s+tour",
    r"(?:the\s+|a\s+)?model\s+tour(?:\s+(?:now|on))?",
    rf"(?:walk|take)\s+{_WHO}\s+through\s+{_MODEL}",
    rf"(?:give|do)\s+{_WHO}\s+a\s+tour\s+of\s+{_MODEL}",
    rf"tour\s+{_MODEL}",
]
_TOUR_NAMED = [rf"{_T}\s+{_POL}(?:(?:start|begin|do|give|run)\s+(?:the\s+|a\s+)?)?tour",
               rf"{_T}\s+{_POL}(?:walk|take)\s+{_WHO}\s+through\s+(?:it|this|that)"]
_PM = r"(?:the\s+)?presenter\s+mode"
_PM_NAMED = r"(?:the\s+)?present(?:er|ation)\s+mode"
_ON_V = r"(?:start|enable|enter|begin|activate|go\s+into|switch\s+(?:on\s+)?to|use)"
_OFF_V = (r"(?:stop|end|exit|leave|disable|deactivate|close|quit|get\s+out\s+of|"
          r"come\s+out\s+of)")


def _presenter_forms(pm: str) -> list[tuple[str, str]]:
    return [("on", rf"(?:turn|switch|put)\s+on\s+{pm}|(?:turn|switch|put)\s+{pm}\s+on|"
                   rf"{_ON_V}\s+{pm}|{pm}\s+on"),
            ("off", rf"(?:turn|switch)\s+off\s+{pm}|(?:turn|switch)\s+{pm}\s+off|"
                    rf"{_OFF_V}\s+{pm}|{pm}\s+off"),
            ("", rf"(?:toggle\s+)?{pm}")]


_MORE_RX: list[tuple[str, str, re.Pattern]] = (
    [("review", "", re.compile(rf"{_SBP}(?:{p}){_SBX}", re.I)) for p in _REVIEW_FORMS]
    + [("review", "day", re.compile(rf"{_T}\s+{_POL}(?:review|recap)(?:\s+(?:it|everything))?",
                                    re.I))]
    + [("tour", "", re.compile(rf"{_SBP}(?:{p}){_SBX}", re.I)) for p in _TOUR_FORMS]
    + [("tour", "", re.compile(p, re.I)) for p in _TOUR_NAMED]
    + [("presenter", w, re.compile(rf"{_SBP}(?:{p}){_SBX}", re.I))
       for w, p in _presenter_forms(_PM)]
    + [("presenter", w, re.compile(rf"{_T}\s+{_POL}(?:{p})|(?:{p})\s+(?:(?:in|on|for)\s+)?{_T}",
                                   re.I))
       for w, p in _presenter_forms(_PM_NAMED)])


def _more(s: str) -> tuple[str, str] | None:
    """(action, text) for a whole-sentence review / tour / presenter form, else None."""
    for action, text, rx in _MORE_RX:
        m = rx.fullmatch(s)
        if not m:
            continue
        if action == "review" and not text:
            p = (m.group("p") or "day").lower()
            text = "week" if p.startswith("week") else "day"
        return action, text
    return None


def control(text: str) -> tuple[str, dict] | None:
    """The panel button his words clearly ask for: (CONTROL, {"action", "text"}); a
    search with nothing to search for asks; None when the words aren't one of the forms."""
    s = _control_text(text)
    if not s:
        return None
    note = note_parts(text)
    if note is not None and (note[0] or is_running()):
        return CONTROL, {"action": "note", "text": note[1]}
    for action, rx in _CONTROL_RX:
        m = rx.fullmatch(s)
        if not m:
            continue
        if action == "search_empty":
            return "ask", {"question": ASK_SEARCH}
        if action == "search":
            if _WEB_TAIL.search(m.group("q")):
                return None
            q = _query(m.group("q"))
            return (CONTROL, {"action": "search", "text": q}) if q else \
                ("ask", {"question": ASK_SEARCH})
        return CONTROL, {"action": action, "text": ""}
    more = _more(s)
    if more is not None:
        return CONTROL, {"action": more[0], "text": more[1]}
    return None


_ONOFF_RX = [
    ("stop_second_brain", re.compile(
        rf"{_OFF}\s+(?:up\s+)?{_T}|(?:turn|switch|shut|power)\s+{_T}\s+(?:off|down)")),
    ("start_second_brain", re.compile(
        rf"{_ON}\s+(?:up\s+)?{_T}|(?:turn|switch|power|fire|boot)\s+{_T}\s+(?:on|up)"))]
# Not his own words (a note, a question): those stay with Claude.
_BUTTONS = {"search", "clear", "bring_back", "pause", "resume", "review", "show_me", "open_note"}


def button(text: str) -> tuple[str, dict] | None:
    """Second Brain on / off or one of its buttons when that is the whole sentence, for the
    quick lane (25 Dec 2026: each waited 3-4 s for Claude). Stricter than intent()."""
    s = _control_text(text).lower()
    if not re.search(r"\b(?:cards|notes)\b", str(text).lower()):       # "close the ... notes"
        for tool, rx in _ONOFF_RX:
            if rx.fullmatch(s):
                return tool, {}
    got = control(text)
    return got if got and got[0] == CONTROL and got[1]["action"] in _BUTTONS else None
