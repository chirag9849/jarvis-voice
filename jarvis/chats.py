"""His Claude chats on this PC: "which chats are done?" and "tell me when Website is
done" (2026-12-25, his standing yes for new abilities: 124 finished turns in 7 days had
waited over 5 minutes while he was busy at the PC).

Free (no model), read-only. The truth is Claude Code's own file per chat,
`%USERPROFILE%\\.claude\\projects\\<folder>\\<id>.jsonl`, one JSON object a line; only the
end of a file is read, and only these files are ever opened. Of a chat's helpers
(`<id>\\subagents\\*.jsonl`) only the file times are looked at. Chats that programs run by
themselves (entrypoint "sdk...", the folders in SKIP) are left out. Cloud chats have no
file here: the box says "on this PC".

What a chat is doing, from its last lines of its own (helpers' lines don't count):
- "done": Claude's last words ended the turn (`stop_reason: end_turn`), nothing came after
  them, and no helper of the chat wrote anything in the last HELPERS_S. His own files
  (1,876 turn ends, 30 days): without that last check 605 notes would have come while a
  helper was still at work, with it 30.
- "ask": the open step is a question to him (ASKS), or the turn ended and its last line
  ends in a question mark.
- "working": a step is open and has begun (`call-started`) or is under QUIET_S old, his
  message or a step's result came under QUIET_S ago, or a helper is at work.
- "quiet": an open step that was never seen to begin, and nothing for QUIET_S: maybe a
  permission card. A maybe on purpose, a long step can look the same.
- "stopped": he interrupted it, it ended in an error, or nothing followed for QUIET_S
  (Claude is quiet that long in 8 of 42,825 waits).
Every read is tolerant: a cut line is skipped, and what can't be read is said, never
taken as "nothing is waiting".

"Tell me when": one thread, only while a watch exists, looks at that one file every
CHECK_S (a file time; the end is read again only when that changed). One note a watch,
then it is gone; it gives up after WATCH_S, and at "shut down" (a design rule) or a restart it is
forgotten. The note is a box only, and waits while a game, a full-screen window, a call, a
recording or a command runs, and while he is away.

The names of his chats go to the box and nowhere else: what these actions return is a
BoxOnly, whose own text is a count. The logs, his command history, Claude and Telegram get
that; only the box shows `.box`. Tests: tests/test_chats.py (made-up files, fake clock).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

log = logging.getLogger("jarvis.chats")

ACTIONS = frozenset({"chats"})
DEFAULTS = {"enabled": True}
ROOT = Path.home() / ".claude" / "projects"
SKIP = re.compile(r"observer-sessions|scratch", re.I)      # folders of programs, not his chats
TAIL, TAIL_BIG = 256 * 1024, 4 * 1024 * 1024               # the end that is read; once more when it holds no message
SMALL = 64 * 1024            # a file without a message under this is a chat not begun
DAY_S = 24 * 3600.0
SHOWN = 6                    # chats in the box
QUIET_S = 180.0
BEGUN_S = 3600.0             # a step that did begin counts as work this long
HELPERS_S = 300.0
SETTLE_S = 20.0              # a turn's end counts for a note after this: Claude often goes on
STUCK_S = 600.0              # "stopped" by silence alone counts for a note after this
CHECK_S = 15.0
WATCH_S, HELD_S = 3 * 3600.0, 12 * 3600.0                  # a watch; one whose note waits for a game
MAX_WATCHES = 5
SAID_S = 600.0               # "tell me when 2 is done": the number of the list shown this lately
IDLE_S = 30.0                # nothing pressed this long: the note stays up until he is back
ASKS = {"AskUserQuestion", "ExitPlanMode"}

COMMANDS = [
    {"bucket": "agents", "action": "chats", "title": "Which Claude chats are done",
     "say": ["which chats are done", "are my Claude chats finished", "which chats need me"],
     "does": "Lists the Claude chats on this PC from the last 24 hours: finished, asking you "
             "something, or still working.",
     "notes": ["free, no AI", "read-only", "names only, never what is in a chat",
               "cloud chats are not on this PC"]},
    {"bucket": "agents", "action": "chats", "title": "Tell me when a Claude chat is done",
     "say": ["tell me when Website is done", "tell me when chat 2 is done",
             "stop telling me about the chats"],
     "does": "Shows one note when that chat finishes its turn or asks you something. It waits "
             "for the end of a game, a full-screen video or a call.",
     "notes": ["free, no AI", "box only, no sound", "for up to 3 hours, and not after a restart"]},
]

_on = False
_hooks = None
clock = time.time            # tests


class BoxOnly(str):
    """A result whose names are for the box alone: as text it is only a count, so every log,
    Claude and Telegram get that. app._flash, apphooks and control mode show `.box`."""

    def __new__(cls, box: str, plain: str):
        s = super().__new__(cls, plain)
        s.box = box
        return s


# ---- one chat's file --------------------------------------------------------------------

@dataclass
class Look:
    """What the end of one file says; no words of the chat are kept, only its name."""
    title: str = ""
    at: float = 0.0              # its last message
    last: str = ""               # end | cut | going | "" (no message found)
    question: bool = False       # the turn ended with a question
    open: dict = field(default_factory=dict)      # a step's id -> [its tool, did it begin]
    program: bool = False        # run by a program, not by him
    lines: int = 0


@dataclass
class Chat:
    path: str
    title: str
    state: str                   # ask | done | quiet | working | stopped
    at: float


# Lines he or the app put in that Claude doesn't answer (/model, "!dir").
_LOCAL = ("<local-command", "<command-name>", "<command-message>", "<bash-")


def _time(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _asks(text: str) -> bool:
    lines = [x for x in text.splitlines() if x.strip()]
    return bool(lines) and lines[-1].rstrip(" *_\"')`").endswith("?")


def parse(data: bytes) -> Look:
    look, own, given, cwd = Look(), "", "", ""
    for raw in data.split(b"\n"):
        try:
            o = json.loads(raw)
        except (ValueError, RecursionError):
            continue                             # cut (still being written), or not JSON
        if not isinstance(o, dict):
            continue
        look.lines += 1
        kind = o.get("type")
        if kind == "custom-title":
            own = str(o.get("customTitle") or "") or own
        elif kind == "ai-title":
            given = str(o.get("aiTitle") or "") or given
        elif kind == "call-started" and o.get("toolUseId") in look.open:
            look.open[o["toolUseId"]][1] = True
        if kind not in ("user", "assistant") or o.get("isSidechain") or \
                o.get("isCompactSummary") or o.get("isVisibleInTranscriptOnly"):
            continue
        msg = o.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        parts = [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []
        texts = [str(p.get("text") or "") for p in parts if p.get("type") == "text"]
        if not parts or kind == "user" and texts and texts[0].startswith(_LOCAL):
            continue
        look.at = _time(o.get("timestamp")) or look.at
        look.program = str(o.get("entrypoint") or "").startswith("sdk")
        cwd, look.last, look.question = str(o.get("cwd") or cwd), "going", False
        if kind == "assistant":
            steps = [p for p in parts if p.get("type") == "tool_use"]
            for p in steps:
                look.open[p.get("id")] = [str(p.get("name") or ""), False]
            if o.get("isApiErrorMessage"):
                look.last = "cut"
            elif not steps and msg.get("stop_reason") in ("end_turn", "stop_sequence", "max_tokens",
                                                          "refusal"):
                look.last, look.question = "end", bool(texts) and _asks(texts[-1])
                look.open.clear()
            continue
        results = [p.get("tool_use_id") for p in parts if p.get("type") == "tool_result"]
        for i in results:
            look.open.pop(i, None)
        if texts and not results:
            if not o.get("isMeta"):
                look.open.clear()                # his next message: what was open is over
            if texts[0].startswith("[Request interrupted"):
                look.last = "cut"
    look.title = " ".join((own or given or re.split(r"[\\/]", cwd.rstrip("\\/"))[-1]).split())
    return look


_looks: dict[str, tuple] = {}        # path -> (time, size, Look)


def _look(path: str) -> Look | None:
    """The end of one file, read again only when it changed. None: it can't be read."""
    try:
        st = os.stat(path)
        had = _looks.get(path)
        if had is not None and had[:2] == (st.st_mtime_ns, st.st_size):
            return had[2]
        for most in (TAIL, TAIL_BIG):
            with open(path, "rb") as f:
                start = max(0, st.st_size - most)
                f.seek(start)
                data = f.read()
            look = parse(data)
            if not start or look.last and look.title:
                break
        look.at = look.at or st.st_mtime
        look.title = look.title or Path(path).parent.name.rsplit("-", 1)[-1] or "A chat"
    except OSError:
        return None
    _looks[path] = (st.st_mtime_ns, st.st_size, look)
    return look


def _helpers_at(path: str) -> float:
    """When a helper of this chat last wrote (its file's time), 0 without helpers."""
    try:
        with os.scandir(os.path.join(path[:-len(".jsonl")], "subagents")) as files:
            return max((f.stat().st_mtime for f in files if f.name.endswith(".jsonl")), default=0.0)
    except OSError:
        return 0.0


def state_of(look: Look, now: float, helpers_at: float = 0.0) -> str:
    quiet = now - look.at
    if any(name in ASKS for name, _ in look.open.values()):
        return "ask"
    if look.last == "cut":
        return "stopped"
    if now - helpers_at < HELPERS_S:
        return "working"
    if look.last == "end":
        return "ask" if look.question else "done"
    if quiet < QUIET_S or quiet < BEGUN_S and any(begun for _, begun in look.open.values()):
        return "working"
    return "quiet" if look.open else "stopped"


_ORDER = ("ask", "done", "quiet", "working", "stopped")
_listed: tuple[float, list, int, bool] | None = None      # the last read, for the same command


_reading = threading.Lock()


def read() -> tuple[list[Chat], int, bool]:
    """(the chats of the last 24 hours in the order they are shown, how many files could not
    be read, is there a folder with chats at all)."""
    with _reading:
        return _read()


def _read() -> tuple[list[Chat], int, bool]:
    global _listed
    now = clock()
    if _listed is not None and 0 <= now - _listed[0] < 5:
        return _listed[1:]
    paths, unread, empty = [], 0, 0
    try:
        folders = [d.path for d in os.scandir(ROOT) if d.is_dir() and not SKIP.search(d.name)]
    except OSError:
        return [], 0, False
    for folder in folders:
        try:
            for f in os.scandir(folder):
                if f.name.endswith(".jsonl") and now - f.stat().st_mtime < DAY_S:
                    paths.append(f.path)
        except OSError:
            unread += 1
    by_name: dict[tuple, Chat] = {}
    for path in paths:
        look = _look(path)
        if look is None or not look.last:
            if look is None or not look.lines or _looks[path][1] > SMALL:
                unread += 1
            else:
                empty += 1
            continue
        if look.program or now - look.at >= DAY_S:
            continue                             # the app touches old files too
        chat = Chat(path, look.title, state_of(look, now, _helpers_at(path)), look.at)
        key = os.path.dirname(path), look.title  # a chat that goes on in a new file: the newer
        if key not in by_name or by_name[key].at < chat.at:
            by_name[key] = chat
    chats = sorted(by_name.values(), key=lambda c: (_ORDER.index(c.state), -c.at))
    if not chats and not unread and empty:
        unread = empty                           # nothing but files without a message: a new format?
    for gone in set(_looks) - set(paths) - {w.path for w in _watches}:
        _looks.pop(gone, None)
    _listed = now, chats, unread, True
    return _listed[1:]


# ---- "which chats are done?" ------------------------------------------------------------

def _ago(seconds: float) -> str:
    m = int(max(0.0, seconds) // 60)
    return "just now" if m < 1 else f"{m} min ago" if m < 60 else f"{m // 60} h ago"


def _line(c: Chat, now: float) -> str:
    quiet = int(max(0.0, now - c.at) // 60)
    return {"ask": f"asks you something ({_ago(now - c.at)})",
            "done": f"finished {_ago(now - c.at)}",
            "quiet": f"quiet for {quiet} min, maybe waiting for your OK",
            "working": "working", "stopped": f"stopped {_ago(now - c.at)}"}[c.state]


_COUNTS = {"ask": "asking you something", "done": "finished", "quiet": "quiet", "working": "working",
           "stopped": "stopped"}
# Not "I can't ..." or "No ...": control mode takes such words for a failed step and asks
# Claude, which costs money and knows no more (control_talk.failed).
CANT_READ = "The Claude chats on this PC are not readable, so I can't tell. Their files may have changed."
NO_FOLDER = "This PC has no folder with Claude chats, so I can't tell."
NONE = "Your Claude chats on this PC: none in the last 24 hours."
_shown: tuple[float, list[str]] = (0.0, [])               # when, and the files behind 1, 2, 3


def list_text(lead: str = "Claude chats on this PC:") -> str:
    global _shown
    chats, unread, there = read()
    if not chats:
        return NO_FOLDER if not there else CANT_READ if unread else NONE
    now = clock()
    top = chats[:SHOWN]
    _shown = now, [c.path for c in top]
    lines = [lead] + [f"{i}. {c.title}: {_line(c, now)}" for i, c in enumerate(top, 1)]
    if len(chats) > SHOWN:
        lines.append(f"And {len(chats) - SHOWN} more.")
    if unread:
        lines.append(f"I couldn't read {unread} more, so I can't tell about {'it' if unread == 1 else 'them'}.")
    counts = [(sum(c.state == s for c in chats), _COUNTS[s]) for s in _ORDER]
    return BoxOnly("\n".join(lines), "Claude chats: " + ", ".join(f"{n} {w}" for n, w in counts if n) + ".")


# ---- "tell me when X is done" -----------------------------------------------------------

@dataclass
class Watch:
    path: str
    title: str
    since: float
    missed: int = 0


_watches: list[Watch] = []
_lock = threading.Lock()
_stop = threading.Event()
_thread: threading.Thread | None = None

_NUMBERS = {w: i for i, ws in enumerate(("one first 1st", "two second 2nd", "three third 3rd",
                                         "four fourth 4th", "five fifth 5th", "six sixth 6th"), 1)
            for w in [str(i), *ws.split()]}
_NUMBER = re.compile(r"(?:the )?(?:number |no )?(\w+)(?: one)?")


def _number(name: str) -> int | None:
    m = _NUMBER.fullmatch(name)
    return _NUMBERS.get(m[1]) if m else None


def _pick(name: str, strict: bool = False) -> tuple[Chat | None, bool]:
    """(the one chat he means, or None; do two or more fit)."""
    from . import replypick
    chats = read()[0]
    n = _number(name)
    if n:
        at, paths = _shown
        path = paths[n - 1] if clock() - at < SAID_S and n <= len(paths) else None
        return next((c for c in chats if c.path == path), None), False
    if not name or not chats:
        return None, False
    if re.fullmatch(r"(?:last|latest|other|next)(?: one)?", name):
        return None, True                        # of which order? He is asked
    got, why = replypick.local_why(name, None, [c.title for c in chats], strict=strict)
    return (chats[got.index] if got is not None else None), why == replypick.TIE


WHICH = "Which one? Say \"tell me when chat 2 is done\"."


def watch(name: str) -> str:
    chats, _, there = read()
    if not chats:
        return list_text()
    chat, several = _pick(name)
    if chat is None and not name:
        going = [c for c in chats if c.state in ("working", "quiet")]
        if not going:
            return list_text("None of them is working right now.")
        chat, several = (going[0], False) if len(going) == 1 else (None, True)
    if chat is None:
        return list_text(WHICH if several else "That name is not among the chats on this PC.")
    now, note = clock(), ""
    if chat.state in ("ask", "done", "stopped"):
        return BoxOnly(f"{chat.title}: {_line(chat, now)}.", "That Claude chat is not working now.")
    if chat.state == "quiet":
        note = f" It has been {_line(chat, now)}."
    with _lock:
        if all(w.path != chat.path for w in _watches):
            if len(_watches) >= MAX_WATCHES:
                return f"I already watch {MAX_WATCHES} chats. Say \"stop telling me about the chats\" first."
            _watches.append(Watch(chat.path, chat.title, now))
        count = len(_watches)
    log.info("chats: watching %d", count)
    _start()
    return BoxOnly(f"I'll tell you when {chat.title} finishes its turn.{note}",
                   "I'll tell you when that Claude chat finishes its turn.")


def unwatch() -> str:
    with _lock:
        n = len(_watches)
        _watches.clear()
    _stop.set()
    return "OK. There was no chat I was watching." if not n else \
        "OK, I won't tell you about " + ("that chat." if n == 1 else f"those {n} chats.")


def _news(w: Watch, now: float) -> str:
    """What to tell him about it now, "" for nothing yet."""
    look = _look(w.path)
    if look is None or not look.last:
        w.missed += 1
        return f"I can't read {w.title} any more, so I stopped watching it." if w.missed >= 4 else ""
    w.missed = 0
    state, quiet = state_of(look, now, _helpers_at(w.path)), now - look.at
    if state == "done" and quiet >= SETTLE_S:
        return f"{w.title} finished its turn."
    if state == "ask" and quiet >= SETTLE_S:
        return f"{w.title} asks you something."
    if state == "stopped" and quiet >= (SETTLE_S if look.last == "cut" else STUCK_S):
        return f"{w.title} stopped before it finished."
    if now - w.since >= WATCH_S:
        return f"{w.title} has not finished after {WATCH_S / 3600:.0f} hours, so I stopped watching it."
    return ""


def tick() -> bool:
    """One look at each watched chat; shows what may show now. False: no watch is left. A
    note that has to wait is worked out anew next time: he may have been there meanwhile."""
    now = clock()
    for w in list(_watches):
        text = _news(w, now)
        if now - w.since >= HELD_S:
            text = ""
        elif not text or _in_the_way():
            continue
        with _lock:
            if w not in _watches:
                continue                         # "stop telling me" came first
            _watches.remove(w)
        if text:
            log.info("chats: one note shown")
            _show(BoxOnly(text, "A Claude chat you asked about has news."))
    return bool(_watches)


def _show(text: str) -> None:
    try:
        from .idlereplay import idle_input_seconds
        here = idle_input_seconds() < IDLE_S
    except Exception:
        here = True
    if here:                                     # his next key would close a held box at once
        _hooks.show(text, status="Claude", hold_s=12.0)
    else:
        _hooks.show_until_input(text, status="Claude")


def _full_screen() -> bool:
    """Does a window fill a whole screen, on any screen (a video on the projector while he works
    at the desk)? One with a title bar is only maximised; one that clicks go through is an overlay."""
    import ctypes
    from . import idlereplay, winfocus
    user32 = ctypes.windll.user32
    for hwnd, _, _ in winfocus.top_windows():
        if user32.GetWindowLongW(hwnd, -16) & 0x00C00000 != 0x00C00000 and \
                not user32.GetWindowLongW(hwnd, -20) & (0x20 | 0x80 | 0x08000000) and \
                idlereplay.covers_screen(hwnd):
            return True
    return False


def _in_the_way() -> bool:
    """A game, a full-screen window, a call, a recording (any program that has a microphone), a
    command in progress, or he is away: the note waits."""
    app = getattr(_hooks, "app", None)
    pcs = getattr(getattr(app, "listener", None), "pc_sound", None)
    for check in (getattr(_hooks, "is_gaming", None), getattr(_hooks, "busy", None),
                  getattr(app, "is_away", None), getattr(pcs, "call_app", None),
                  getattr(pcs, "mic_taken", None), _full_screen):
        try:
            if check is not None and check():
                return True
        except Exception as e:
            log.debug("chats: a check failed (%s)", type(e).__name__)
    return False


def _loop(stop: threading.Event) -> None:
    while not stop.wait(CHECK_S):
        try:
            if not tick():
                with _lock:
                    if not _watches:             # none was added meanwhile
                        stop.set()
        except Exception as e:                   # never its words: they may hold a chat's name
            log.warning("chats: a check failed (%s)", type(e).__name__)


def _start() -> None:
    global _thread, _stop
    with _lock:
        if _hooks is None or not _watches or _thread is not None and _thread.is_alive() and \
                not _stop.is_set():
            return
        _stop = threading.Event()
        _thread = threading.Thread(target=_loop, args=(_stop,), daemon=True, name="jarvis-chats")
        _thread.start()


# ---- the words --------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|please|jarvis|okay|ok|hey|just|and) )*"
_CL = r"(?:claude|cloud|claud|clawed)(?: code)?"
_ANY = rf"(?:(?:of )?(?:my|the|these|those) )?(?:{_CL} )?(?:chats?|sessions?)"
_IS = (r"(?:done|finished|complete|completed|ready|waiting|working|running|still (?:working|running|going)|"
       r"need(?:s|ing)? me|stuck)")
_LIST = [re.compile(rf"{_POL}(?:{p})(?: (?:yet|now|right now))?") for p in (
    rf"(?:which|what|any)(?: one)?(?: of)? {_ANY} (?:(?:are|is|have|has) )?(?:all )?{_IS}",
    rf"(?:are|is|have|has) (?:any |all |any of |all of )?{_ANY} (?:all )?{_IS}",
    rf"(?:how are|what are) (?:my|the) {_CL} (?:chats|sessions) doing",
    rf"(?:kaun ?si|konsi|kaun ?se|kaunse) (?:{_CL} )?chats? (?:khatam|done|complete|ready|finish)(?: ho (?:gaye|gayi|gaya))?"
    rf"(?: hai| hain)?",
)]
_WATCH = [re.compile(rf"{_POL}(?:{p})") for p in (
    r"(?:tell|notify|alert|inform|let) me (?:know )?(?:when|once|as soon as) (?P<name>.+?)"
    r"(?:'s| is| are| has| have)?(?: been| all)? (?:done|finished|finishes|finish|complete|completed|completes)"
    r"(?: working| its turn| now)?",
    r"(?:jab )?(?P<name>.+?) (?:khatam|done|complete|finish) ho (?:jaye|jaaye|jae|jaaye)(?: (?:to|toh|tab))?"
    r"(?: mujhe)? (?:batana|bata dena|bata do|bolna|bol dena)",
)]
_UNWATCH = re.compile(
    rf"{_POL}(?:stop|don'?t|do not|no need to) (?:telling|tell|notifying|notify|watching|watch)(?: me)?"
    rf"(?P<what> (?:(?:about|when|for|on) )?{_ANY}(?: (?:is|are) (?:done|finished))?)?(?: anymore| any more)?")
_NOT = re.compile(r"\b(?:whatsapp|telegram|instagram|slack|discord|teams|messenger|gmail|outlook|e?-?mails?|"
                  r"messages?|group|unread|chat ?gpt|gemini|grok|perplexity)\b")
_CHAT = re.compile(rf"\b(?:{_CL} )?chats?\b|\b{_CL} sessions?\b|^{_CL}$")
# Without the word "chat" these are something else, whatever a chat is called.
_OTHER = set("""timer alarm download downloads upload uploads update updates install installation game match movie
film song video episode show series playlist album music meeting call class lunch dinner food laundry charging
battery print printing scan copy render export it this that he she they you we i everything all work job the my a""".split())


def _name(said: str) -> tuple[str, bool]:
    """("website", did he say that it is a chat) of "my website chat"."""
    chat = bool(_CHAT.search(said))
    name = _CHAT.sub(" ", said) if chat else said
    name = re.sub(rf"\b(?:on|in) {_CL}\s*$", "", name)
    name = re.sub(r"^\s*(?:the |my |all |of |called |named )+|\s+(?:called|named)\s*$", "", " ".join(name.split()) + " ")
    return ("" if name.strip() in ("the", "my", "all", "") else name.strip()), chat


def _one(text: str) -> tuple[str, dict] | None:
    from .commands import normalize
    t = normalize(text or "").replace("’", "'")
    if not t:
        return None
    if any(rx.fullmatch(t) for rx in _LIST):
        return "chats", {"op": "list"}
    m = _UNWATCH.fullmatch(t)
    if m and (m["what"] or _watches):
        return "chats", {"op": "unwatch"}
    m = next((m for m in (rx.fullmatch(t) for rx in _WATCH) if m), None)
    if m is None or len(m["name"].split()) > 8 or re.search(r"\b(?:is|are|done|finished)\b", m["name"]):
        return None
    name, chat = _name(m["name"])
    if not chat or _NOT.search(name):
        # Only a name that one of his chats has: "tell me when the download is done" isn't one,
        # nor is a chat in WhatsApp.
        if set(name.split()) <= _OTHER:
            return None
        got, several = _pick(name, strict=True)
        if got is None and not several:
            return None
    return "chats", {"op": "watch", "name": name}


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    if not _on:
        return None
    got = _one(text)
    if got is None or not (alt and alt.strip()):
        return got
    other = _one(alt)
    if other is None:
        # The other hearing is something else altogether: not sure enough (a design rule).
        return got if re.search(r"\b(?:chats?|done|finish\w*|complete\w*|telling)\b", alt.lower()) and \
            not _NOT.search(alt.lower()) else None
    if got[1]["op"] == other[1]["op"] == "watch" and _pick(got[1]["name"])[0] is None and \
            _pick(other[1]["name"])[0] is not None:
        return other                             # that hearing has the name right
    return got


def asks(text: str):
    return match(text)


def plan(name: str, args: dict | None = None):
    from .tools import Plan, ToolError
    a = dict(args or {})
    op, who = str(a.get("op") or "list"), str(a.get("name") or "").strip().lower()
    if op == "list":
        return Plan("Claude chats  ·  which are done", list_text)
    if op == "watch":
        return Plan(f"Claude chats  ·  tell you when {who or 'it'} is done", lambda: watch(who))
    if op == "unwatch":
        return Plan("Claude chats  ·  stop telling you", unwatch)
    raise ToolError("Ask which chats are done, or say \"tell me when\" and the chat's name.")


# ---- on and off -------------------------------------------------------------------------

def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks


def stop() -> None:
    """Shut down (a design rule): the watching ends, and nothing is remembered."""
    global _on, _hooks, _listed, _shown
    _on, _hooks, _listed, _shown = False, None, None, (0.0, [])
    _stop.set()
    with _lock:
        _watches.clear()
    _looks.clear()
