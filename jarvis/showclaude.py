""""Show Claude this": a picture of the window in front (or of a screen) into the Claude
desktop app's message box (2026-12-25, new ability 9: 140 screen snips in a month, the
Claude app was next in 73). He types his words and presses Enter: Jarvis never does.

Free (no model), local. In order: refuse (a game running, Claude itself in front, a password
manager, chat, mail, bank or account page in the picture), take the picture with Jarvis's own
box left out, put it on the clipboard, bring Claude up, find its message box (UI Automation,
measured on his PC 2026-12-25: the one "tiptap ProseMirror" edit named "Prompt"), press
Ctrl+V with the cursor in it, then put his copied text back. No Claude window or no message
box: the picture stays on the clipboard and the box says so; it is never pasted anywhere else.
Only plain copied text can be put back; anything else is said.

"What is this?" (2026-12-25): the same picture of the window in front, with the same refusals,
goes to Claude Haiku once (`summarize.ask_claude`) and a short answer comes in the box.
"""
from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import re
import struct
import time

log = logging.getLogger("jarvis.showclaude")

ACTIONS = frozenset({"show_claude", "what_is_this"})

DEFAULTS = {
    "enabled": True,
    "settle_s": 0.3,        # after Claude comes to the front
    "focus_wait_s": 0.8,    # for the cursor to arrive in the message box
    "restore_s": 2.0,       # after Ctrl+V, before his own copy goes back (the app reads it late)
}

OFF = "Showing Claude the screen is off."
AT_PC = "That needs you at the PC, so I didn't do it."
GAME = "A game is running, so I didn't take a picture or bring Claude up."
NO_WINDOW = "There's no window in front to show."
IS_CLAUDE = ("That's Claude itself in front, so there's nothing to show it. Bring up the "
             "window you mean, or say \"show Claude my screen\".")
NOTHING_IN_FRONT = "There's no window in front to look at."
PASSWORDS = "A password manager or password window is in that picture, so I didn't take it."
PRIVATE = ("A chat, mail, bank or account page is in that picture, so I didn't take it. "
           "Win+Shift+S still works.")
PRIVATE_LOOK = ("A private window, chat, mail, bank, account or sign-in page, a password box or a page "
                "whose address I can't read is in that picture, so I didn't take it.")
MOVED = "Another window came up, so I dropped the picture. Say it again."
NO_PICTURE = "I couldn't take the picture."
NO_CLIPBOARD = "Windows didn't let me put the picture on the clipboard."
ON_CLIPBOARD = " The picture is on your clipboard: press Ctrl+V where you want it."
NOT_OPEN = "I couldn't find the Claude app."
NOT_FRONT = "I couldn't bring Claude to the front."
NO_BOX = "I couldn't find Claude's message box."
CHANGED = "The window or cursor changed, so I didn't paste."
OTHER_COPY = "Something else was copied just then, so I didn't paste."
NOT_PASTED = "Windows didn't let me press paste."
PASTED = "Pasted a picture of {what} into Claude's message box. You press Enter."
NOT_BACK = " What you had copied before isn't back on the clipboard (try Win+V)."
NOT_BACK_PRIVATE = " What you had copied was marked private, so I didn't put it back."

COMMANDS = [
    {"bucket": "apps", "action": "show_claude",
     "say": ["show Claude this", "show Claude my screen", "send this screen to Claude",
             "paste a screenshot into Claude", "show Claude screen 3", "Claude ko ye dikhao"],
     "does": "Takes a picture of the window in front (or of a screen, when you say screen) "
             "and pastes it into the Claude app's message box. You type and press Enter.",
     "notes": ["free and local", "never presses Enter", "never pastes into another app",
               "not password managers, chats, mail or bank pages"]},
    {"bucket": "reading", "action": "what_is_this",
     "say": ["what is this", "what am I looking at", "what does this error mean", "ye kya hai"],
     "does": "Looks once at the window in front and says in the box what it is.",
     "notes": ["uses Claude (a few paise each)", "works during games",
               "not password managers, chats, mail or bank pages"]},
]

_cfg: dict = dict(DEFAULTS)
_on = False
_hooks = None
_tools = None


def enable(cfg: dict | None = None, hooks=None, tools=None) -> None:
    global _cfg, _on, _hooks, _tools
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _hooks, _tools = hooks, tools


def disable() -> None:
    global _cfg, _on, _hooks, _tools
    _cfg, _on, _hooks, _tools = dict(DEFAULTS), False, None, None


# ---- the words ---------------------------------------------------------------------------

def _rules() -> list:
    from .pccontrol import _SCREEN
    pol = r"(?:(?:and|so|okay|ok|hey|jarvis|please|also|just|now|can you|could you|would you|will you) )*"
    tail = r"(?: (?:please|for me|now|then|jarvis|okay|ok|too|once|quickly))*"
    # The hearing writes "Claude" as "cloud" too; "the cloud" is something else.
    claude = r"(?:(?:the )?claude(?: (?:desktop )?(?:app|chat))?|(?:claud|cloud|clod)(?: (?:app|chat))?)"
    shot = r"(?:screen ?shot|screen grab|snip|picture|photo)"
    window = (r"(?:(?:this|that|it)(?: (?:current )?(?:window|page|error|app|thing|one|tab))?|"
              r"(?:the |my )(?:current |front )?(?:window|page|error))")
    screen = rf"(?:(?:what's|what is|whats) on (?:my |the )?screen|(?P<scr>{_SCREEN}))"
    thing = (rf"(?:(?:(?:a |an |the )?{shot} of )?(?:{screen}|{window})|(?:(?:a|the|this) )?{shot})")
    hi_show = r"(?:dikhao|dikha(?: ?do)?|dikha de|dikhado|bhejo|bhej(?: ?do)?|bhej de)"
    hi_this = r"(?:ye|yeh|isko|ise)"
    return [re.compile(rf"^{pol}{p}{tail}$") for p in (
        rf"(?:show|send|give) {claude} {thing}",
        rf"(?P<verb>show|send|paste|share|give|put|attach|drop|add|copy) {thing} (?:to|into|in|with|on) {claude}",
        rf"(?:{hi_this} )?{claude} ko (?:(?:{hi_this}|screen|{shot}) )*{hi_show}",
        rf"{hi_this} (?:(?:screen|{shot}) )?{claude} ko {hi_show}",
    )]


_RX: list = []


def _one(text: str) -> dict | None:
    from .commands import normalize
    from .pccontrol import _screen_spec
    if not _RX:
        _RX.extend(_rules())
    t = normalize((text or "").replace("’", "'"))
    for rx in _RX:
        m = rx.match(t)
        if not m:
            continue
        # "Paste this into Claude" means what he copied: only show and send take a bare "this".
        if m.groupdict().get("verb") not in (None, "show", "send") and not re.search(
                r"\b(?:screen\w*|snip|picture|photo)\b", t):
            continue
        if "scr" in m.groupdict() and m.group("scr") is not None:
            sm = m
        else:
            sm = None
        if sm is not None or re.search(r"\bscreen\b(?! ?(?:shot|grab))", t):
            return {"what": "screen", "screen": _screen_spec(sm)}
        return {"what": "window", "screen": ""}
    return None


# "What is this": never a song, a video, a message or what a page is about (other requests).
_SEEN = (r"(?:window|app|application|program|page|website|site|error(?: message)?|pop ?up|dialog(?: box)?|"
         r"thing|picture|image|photo|chart|graph|diagram|screen)")
_WHAT = re.compile(
    r"^(?:(?:and|so|okay|ok|hey|jarvis|please|can you|could you) )*(?:"
    rf"(?:what's|whats|what is) this(?: {_SEEN})?(?: (?:here|on (?:my|the) screen|in front(?: of me)?))?|"
    rf"what (?:am i|i am|i'm) looking at|tell me what this(?: {_SEEN})? is|"
    rf"what does this (?:error(?: message)?|pop ?up|dialog(?: box)?|chart|graph|diagram) mean|"
    rf"what does this mean|(?:ye|yeh) kya likha hai|"
    rf"explain this (?:error(?: message)?|pop ?up|dialog(?: box)?|chart|graph|diagram|picture|image)|"
    rf"(?:ye|yeh)(?: {_SEEN})? kya hai)(?: (?:please|jarvis))*$")


def _asks_what(text: str) -> bool:
    from .commands import normalize
    return bool(_WHAT.match(normalize((text or "").replace("\u2019", "'"))))


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Whole requests only (a design rule)."""
    if not _on:
        return None
    if alt and alt.strip() and _asks_what(text) != _asks_what(alt):
        return False                     # both hearings: it costs money ("what is this song" isn't it)
    if _asks_what(text):
        return "what_is_this", {}
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip() and _one(alt) is None and not re.search(
            r"\b(?:claude|claud|cloud|clod|screen|show|dikha\w*)\b", alt.lower()):
        return None                  # the other hearing is about something else
    return "show_claude", got


def asks(text: str):
    got = match(text)                    # "what is this" Claude took for talk stays talk
    return got if got and got[0] == "show_claude" else None


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    if not _on:
        raise ToolError(OFF)
    if name == "what_is_this":
        return Plan("What is this  ·  the window in front", what_is_this)
    a = dict(args or {})
    what = "screen" if a.get("what") == "screen" else "window"
    spec = str(a.get("screen") or "front")

    def work():
        try:
            return run(what, spec)
        except Exception:
            log.exception("show claude failed")
            return "I couldn't show Claude that."
    return Plan(f"Show Claude  ·  the {what}", work)


# ---- the run -----------------------------------------------------------------------------

def _cancelled() -> bool:
    try:
        return bool(_hooks is not None and _hooks.cancelled())
    except Exception:
        return False


def _refused(text: str):
    from .typer import Restricted
    return Restricted(text)


def _overlap(a, b) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _why_not(w, hwnd: int) -> str:
    """Why a picture with this window in it may not be taken, or ""."""
    from . import agent, eyes, summarize, wispr
    i = w.info(hwnd)
    exe, title = (i.get("exe") or "").lower(), i.get("title") or ""
    if agent.BLOCKED_EXES.get(exe) in ("a password manager", "a password prompt") or \
            agent.SWITCH_NEVER[1][0].search(title):
        return PASSWORDS
    if i.get("pid") == os.getpid():
        return ""
    if exe in summarize.CHAT_APPS:
        return PRIVATE
    url = i.get("url") or ""
    kind = agent.classify(exe, title, url)[0]
    browser = exe in wispr.BROWSERS
    if kind in ("look", "chat") or browser and (kind == "blocked" or
                                               url and summarize.private_page(url)):
        return PRIVATE
    # Control mode's own rule for pictures that leave the PC (none outside it).
    return eyes.picture_no(hwnd, exe, title, url)


# Any program named like a password keeper, and browsers whose address can't be read (review 2026-12-25).
_KEEPER_EXE = re.compile(r"pass(?!age)|keeper|keeweb|roboform|vault|authenticator|authy", re.I)
_OTHER_BROWSER = re.compile(r"^(?:arc|zen|comet|dia|chromium|chrome_proxy|thorium|floorp|librewolf|waterfox|palemoon|"
                            r"duckduckgo|whale|browser|yandex|sidekick|iridium|ungoogled|mullvad|tor|iexplore)\b", re.I)
_CODE_PAGE = re.compile(r"(?:\b|_)otp(?:\b|_)|\bone[- ]time (?:password|passcode|code|pin)\b|\bverification code\b|"
                        r"\b2fa\b|\btwo[- ](?:factor|step)\b", re.I)


def private_kinds(i: dict) -> tuple:
    """What is private about this window, by control mode's lists: "private window", "passwords",
    "bank", "sign-in", "mail", "chat" ... i: World.info; its name is None when it couldn't be read.
    What can't be identified counts as private."""
    from . import agent, control_see, livestate
    if not i["exe"]:
        return ("unknown program",)
    exe, title, url, name = i["exe"], i["title"], i.get("url") or "", i.get("name", "")
    kinds = control_see.window_kinds(exe, title, name or "") + control_see.url_kinds(url)
    if exe in livestate.BROWSER_EXES | agent.BROWSERS and (
            name is None or not url):
        kinds += ("unknown address",)
    if _KEEPER_EXE.search(exe):
        kinds += ("passwords",)
    if _OTHER_BROWSER.search(exe):
        kinds += ("unknown address",)
    if _CODE_PAGE.search(f"{title} {url}"):
        kinds += ("sign-in",)
    return kinds + tuple(k for k, p in control_see._TITLES if p.match(title))


def _why_not_look(w, hwnd: int) -> str:
    """The same for "what is this", which he says without a thought of what else is in the picture:
    control mode's whole rule for pictures (2026-12-25)."""
    from . import control_see
    i = w.info(hwnd)
    if i.get("pid") == os.getpid():
        return ""
    kinds = private_kinds(i)
    # A video in full screen hides the address: YouTube and Netflix are known by the title, as in no_picture
    # (review 2026-12-25). The window's name must be readable: it says "(Incognito)".
    if kinds == ("unknown address",) and i.get("name") and not i.get("url") and not control_see._unseen(i["title"]):
        kinds = ()
    if kinds or w.secret_box(hwnd) or control_see.no_picture(
            i["exe"], i["title"], i.get("url") or "", i.get("name") or ""):
        return PRIVATE_LOOK
    return ""


def _in_picture(w, targets: list, look_only: bool = False) -> str:
    """The first reason against any window that shows in one of the rectangles. targets:
    (rect, hwnd) for a window (it and what lies over it), (rect, 0) for a screen (top
    down, to the first ordinary window that covers it)."""
    wins = w.windows()
    for rect, front in targets:
        if front:
            look = [front] + (wins[:wins.index(front)] if front in wins else [])
        else:
            look = wins
        area = (rect[2] - rect[0]) * (rect[3] - rect[1])
        for h in look:
            if w.minimised(h) or not _overlap(w.rect(h), rect):
                continue
            why = _why_not(w, h) or look_only and _why_not_look(w, h)
            if why:
                return why
            if not front and w.solid(h) and _overlap(w.rect(h), rect) >= 0.9 * area:
                break
    return ""


def _screens(w, spec: str, front: int):
    """(monitors, what to call them) for a screen request, or (None, why not)."""
    from .pccontrol import resolve_screens
    mons = w.monitors()
    if not mons:
        return None, "I can't see any screens."
    if spec in ("", "front"):
        rect = w.rect(front) if front else None
        best = max(mons, key=lambda m: _overlap(m["rect"], rect)) if rect else None
        if best is None or not _overlap(best["rect"], rect):
            best = next((m for m in mons if m.get("primary")), mons[0])
        picked = [best]
    else:
        picked = resolve_screens(spec, mons)
        if isinstance(picked, str):
            return None, picked
    return picked, f"screen {picked[0]['number']}" if len(picked) == 1 else "your screens"


def _is_composer(f: dict | None) -> bool:
    """Claude's message box (never a search box, a password or a read-only one)."""
    return bool(f) and f.get("type") == "EditControl" and not f.get("password") and \
        f.get("readonly") is not True and "prosemirror" in str(f.get("cls") or "").lower() and \
        bool(re.match(r"(?:prompt$|write your prompt|reply to claude|message claude|how can i help)",
                      str(f.get("name") or "").strip(), re.I))


def _mine(w, f: dict | None, hwnd: int) -> bool:
    h = int((f or {}).get("hwnd") or 0)
    return bool(h) and w.same_window(h, hwnd)


def _message_box(w, hwnd: int) -> dict | None:
    """Claude's message box with the cursor in it, or None."""
    f = w.focused()
    if _is_composer(f) and _mine(w, f, hwnd):
        return f
    def composers() -> list:
        return [b for b in w.boxes(hwnd) if _is_composer(b) and not b.get("offscreen")
                and b.get("enabled") is not False]
    found = composers()
    if not found:                       # an Electron app can fill its tree on the first look
        w.sleep(0.3)
        found = composers()
    if len(found) != 1 or not w.set_focus(found[0]):
        return None
    end = time.monotonic() + float(_cfg["focus_wait_s"])
    while True:
        w.sleep(0.05)
        f = w.focused()
        if _is_composer(f) and _mine(w, f, hwnd):
            return f
        if time.monotonic() >= end:
            return None


def _paste(w, hwnd: int, seq: int) -> str | None:
    """Ctrl+V into Claude's message box; "" when pressed, None when he said terminate (nothing
    pressed), else why not."""
    from .typer import same_box
    box = _message_box(w, hwnd)
    if box is None:
        return NO_BOX
    if _cancelled():
        return None
    now = w.focused()
    front = w.foreground()
    if not (w.same_window(front, hwnd) and w.is_claude(front) and _is_composer(now)
            and same_box(now, box)):
        return CHANGED
    if w.clip_seq() != seq:
        return OTHER_COPY
    try:
        w.paste()
    except RuntimeError as e:
        log.info("show claude: Windows refused the keys (%s)", e)
        return NOT_PASTED
    return ""


def run(what: str = "window", spec: str = "front"):
    if not _on:
        return OFF
    if _tools is not None and getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    with _com():
        return _run(WORLD, what, spec)


def _picture(w, rect: tuple, targets: list, look_only: bool = False):
    """(the picture, ""), or (None, why there is none)."""
    if rect[2] <= rect[0] or rect[3] <= rect[1]:
        return None, NO_PICTURE
    why = _in_picture(w, targets, look_only)
    if why:
        return None, _refused(why)
    with w.box_out() as clear:
        if not clear:
            return None, "I couldn't get my own box out of the way, so I took no picture."
        try:
            img = w.capture(rect)
        except Exception:
            log.warning("show claude: couldn't capture", exc_info=True)
            return None, NO_PICTURE
        # A window that came up after the first look is in the picture (review 2026-12-25).
        front = targets[0][1]
        if front and not w.same_window(w.foreground(), front):
            return None, MOVED
        why = _in_picture(w, targets, look_only)
        return (None, _refused(why)) if why else (img, "")


def what_is_this():
    """One picture of the window in front, a short answer for the box alone."""
    if not _on:
        return OFF
    if _tools is not None and getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    from . import eyes, summarize
    from .chats import BoxOnly
    w = WORLD
    with _com():
        w.prepare()
        if _cancelled():
            return ""
        front = w.foreground()
        if not front or w.is_shell(front) or w.info(front).get("pid") == os.getpid():
            return NOTHING_IN_FRONT
        rect = tuple(w.rect(front))
        img, why = _picture(w, rect, [(rect, front)], look_only=True)
    if img is None:
        return why
    if _cancelled():
        return ""
    summarize._say("Looking at the window")
    try:
        said = summarize.ask_claude("look", [], image=eyes.png_bytes(eyes.downscale(img)[0]))
    except summarize.ClaudeDown as e:
        return {summarize.PAUSED: "Claude is paused for credit, so I can't look right now.",
                summarize.NO_CLAUDE: "I can't reach Claude right now, so I can't look."}.get(
                    str(e), "Claude gave no answer. Ask again.")
    return BoxOnly(said, "Said what the window in front is.")


def _run(w, what: str, spec: str):
    w.prepare()
    if w.gaming():
        return GAME
    if _cancelled():
        return ""
    front = w.foreground()
    if front and (w.is_shell(front) or w.info(front).get("pid") == os.getpid()):
        front = 0
    if what == "screen":
        picked, shown = _screens(w, spec, front)
        if picked is None:
            return shown
        rects = [tuple(m["rect"]) for m in picked]
        targets = [(r, 0) for r in rects]
        rect = (min(r[0] for r in rects), min(r[1] for r in rects),
                max(r[2] for r in rects), max(r[3] for r in rects))
    else:
        if not front:
            return NO_WINDOW
        if w.is_claude(front):
            return IS_CLAUDE
        rect, shown = tuple(w.rect(front)), "the window"
        targets = [(rect, front)]
    img, why = _picture(w, rect, targets)
    if img is None:
        return why
    if _cancelled():
        return ""
    kind = w.clip_kind()                        # "empty" / "text" / "private" / "other"
    text = w.clip_text() if kind == "text" else ""
    if kind == "text" and not text:
        kind = "other"
    if not w.set_picture(img):
        return NO_CLIPBOARD
    seq = w.clip_seq()

    def put_back() -> str:
        """His copy back where it was; what to add when it isn't."""
        if kind == "empty" or w.clip_seq() != seq:      # he copied something since: his
            return ""
        if kind == "private":
            return NOT_BACK_PRIVATE
        return "" if kind == "text" and w.set_text(text) else NOT_BACK

    hwnd = w.claude_window()
    if not hwnd:
        return NOT_OPEN + ON_CLIPBOARD
    if not w.bring_up(hwnd):
        return NOT_FRONT + ON_CLIPBOARD
    w.sleep(float(_cfg["settle_s"]))
    no = None if _cancelled() else _paste(w, hwnd, seq)
    if no is None:
        put_back()              # "terminate" before the paste: nothing pasted, his copy back
        return ""
    if no:
        log.info("show claude: not pasted (%s)", no)
        return no + ("" if no == OTHER_COPY else ON_CLIPBOARD)
    w.sleep(float(_cfg["restore_s"]))
    log.info("show claude: pasted a picture of %s (%dx%d)", what, rect[2] - rect[0], rect[3] - rect[1])
    return PASTED.format(what=shown) + put_back()


def _com():
    """UI Automation needs COM on the thread a plan runs on (the real side only)."""
    if type(WORLD) is World:
        try:
            import uiautomation as auto
            return auto.UIAutomationInitializerInThread()
        except Exception:
            return contextlib.nullcontext()
    return contextlib.nullcontext()


# ---- the Windows side (tests replace WORLD) ----------------------------------------------

CF_BITMAP, CF_DIB, CF_UNICODETEXT, CF_HDROP = 2, 8, 13, 15
# What an app sets on a copy it doesn't want kept or passed on (password managers).
_PRIVATE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")


def dib(img) -> bytes:
    """An RGB array (h, w, 3) as a CF_DIB: 24 bit, bottom row first, BGR, rows to 4 bytes."""
    import numpy as np
    h, w = img.shape[:2]
    row = (w * 3 + 3) // 4 * 4
    out = np.zeros((h, row), np.uint8)
    out[:, :w * 3] = img[::-1, :, ::-1].reshape(h, w * 3)
    return struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, row * h, 0, 0, 0, 0) + out.tobytes()


def set_clipboard_picture(img) -> bool:
    data = dib(img)
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")   # our own argtypes
    kernel32.GlobalAlloc.restype = kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    for _ in range(10):                          # another app may hold it for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        h = kernel32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            return False
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        user32.EmptyClipboard()
        if user32.SetClipboardData(CF_DIB, h):
            return True
        kernel32.GlobalFree(h)
        return False
    finally:
        user32.CloseClipboard()


def clipboard_kind() -> str:
    user32 = ctypes.windll.user32
    if not user32.CountClipboardFormats():
        return "empty"
    if any(user32.IsClipboardFormatAvailable(user32.RegisterClipboardFormatW(n))
           for n in _PRIVATE_FORMATS):
        return "private"
    from . import wispr
    if wispr.clipboard_kept_out():
        return "private"
    has = user32.IsClipboardFormatAvailable
    if has(CF_UNICODETEXT) and not (has(CF_HDROP) or has(CF_DIB) or has(CF_BITMAP)):
        return "text"
    return "other"


class World:
    """The real side: jarvis.typer's World for windows, the focus, a window's boxes and the
    keys; pccontrol's capture; wispr's clipboard. Tests use a fake with these methods."""

    def __init__(self):
        self._t = None

    @property
    def t(self):
        if self._t is None:
            from . import typer
            self._t = typer.World()
        return self._t

    def prepare(self) -> None:
        self.t.prepare()                        # physical pixels on this thread

    def gaming(self) -> bool:
        return self.t.gaming()

    def foreground(self) -> int:
        return int(self.t.foreground() or 0)

    def is_shell(self, hwnd: int) -> bool:
        return self.t.is_shell(hwnd)

    def same_window(self, a: int, b: int) -> bool:
        return self.t.same_window(a, b)

    def info(self, hwnd: int) -> dict:
        from . import wispr
        exe = (self.t.exe(hwnd) or "").lower()
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        return {"exe": exe, "title": self.t.title(hwnd) or "", "pid": int(pid.value),
                "url": self.t.url(hwnd) if exe in wispr.BROWSERS else "",
                "name": self._name(hwnd) if exe in wispr.BROWSERS else ""}

    def _name(self, hwnd: int) -> str | None:
        """The window's accessibility name: only there Chromium says "(Incognito)"."""
        try:
            import uiautomation as auto
            return auto.ControlFromHandle(hwnd).Name or None
        except Exception:
            return None

    def secret_box(self, hwnd: int) -> bool:
        """Is a password box in this window? Can't tell: yes."""
        try:
            boxes = self.t.native_boxes(hwnd)
            return len(boxes) >= 300 or any(b["password"] for b in boxes)
        except Exception:
            return True

    def is_claude(self, hwnd: int) -> bool:
        """The desktop app's window (Claude Code in an old console is claude.exe too)."""
        return (self.t.exe(hwnd) or "").lower() == "claude.exe" and \
            self.t.cls(hwnd).startswith("Chrome_WidgetWin")

    def windows(self) -> list[int]:
        from .winfocus import top_windows
        return [h for h, _, _ in top_windows()]

    def claude_window(self) -> int:
        for h in self.windows():                 # topmost first: the one used last
            if self.is_claude(h):
                r = self.rect(h)
                if self.minimised(h) or r[2] - r[0] >= 400 and r[3] - r[1] >= 300:
                    return h
        return 0

    def minimised(self, hwnd: int) -> bool:
        return bool(ctypes.windll.user32.IsIconic(ctypes.c_void_p(hwnd)))

    def solid(self, hwnd: int) -> bool:
        """An ordinary window, which hides what's under it (not an overlay or tool window)."""
        ex = ctypes.windll.user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20)
        return not ex & (0x8 | 0x20 | 0x80 | 0x80000)     # topmost, transparent, tool, layered

    def rect(self, hwnd: int):
        from .eyes import window_rect
        return window_rect(hwnd)

    def monitors(self) -> list:
        from .pccontrol import _monitors
        return _monitors()

    @contextlib.contextmanager
    def box_out(self):
        """Jarvis's own box out of the picture; False when it can't be."""
        overlay = getattr(getattr(_hooks, "app", None), "overlay", None)
        fn = getattr(overlay, "out_of_pictures", None)
        if fn is None:
            yield True                           # no box at all (a typed test run)
            return
        try:
            ok = fn(True).wait(1.0)
            time.sleep(0.1)                      # a frame or two of the desktop
            yield ok
        finally:
            fn(False)

    def capture(self, rect):
        from .pccontrol import _capture_real
        return _capture_real(rect)

    def clip_kind(self) -> str:
        return clipboard_kind()

    def clip_text(self) -> str:
        from . import wispr
        return wispr.clipboard_text()

    def set_text(self, text: str) -> bool:
        from . import wispr
        return wispr.set_clipboard(text)

    def set_picture(self, img) -> bool:
        return set_clipboard_picture(img)

    def clip_seq(self) -> int:
        from . import wispr
        return wispr.clipboard_seq()

    def bring_up(self, hwnd: int) -> bool:
        return self.t.bring_up(hwnd)

    def focused(self) -> dict | None:
        return self.t.focused()

    def boxes(self, hwnd: int) -> list:
        return self.t.native_boxes(hwnd)

    def set_focus(self, box: dict) -> bool:
        return self.t.set_focus(box)

    def paste(self) -> None:
        self.t.d.press(["ctrl"], "v")

    def sleep(self, s: float) -> None:
        time.sleep(s)


WORLD = World()
