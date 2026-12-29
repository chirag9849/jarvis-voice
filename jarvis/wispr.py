"""Wispr Flow hands-free dictation by voice, copied to the clipboard.

Design note: "Can I say something like, 'Hey Jarvis, open Wispr Flow'? What it
does is it starts recording, like the hands-free recording thing, which is like pressing
Alt + Q twice. Then, when I'm done talking, it stops that recording, and it copies that to
my clipboard automatically."

How (Wispr Flow's own shortcuts, read from its config each time, so a change there is
followed; his were: push-to-talk Left Alt + Q, copy last transcript Shift + Alt + X, no
separate hands-free key):
  1. double-press push-to-talk = hands-free (Wispr's docs: within half a second)
  2. Jarvis sees Wispr Flow take the mic (pcaudio.mic_taken), else it says it didn't start
  3. the listener watches the mic for speech (Listener.speech_watch); after `silence_s`
     of quiet once he has talked, push-to-talk once more = stop (Wispr writes the text
     into whatever box has the cursor, as usual)
  4. once Wispr has the text (its paste changes the clipboard, or a few seconds pass),
     Jarvis reads it from Wispr's own history (`flow.sqlite`, read-only) and puts it on
     the clipboard. 2026-11-20 11:15 (owner: "once the typing is done, it automatically
     switches the Brave tab to some other random tab"): Wispr's "copy last transcript"
     key, Shift+Alt+X, is also one of Brave's tab shortcuts, so that key is pressed only
     when the history can't be read and no browser is in front.
  5. (owner, same message: "right after the typing is done, it notes it down. It should
     ask me to send the message ... I have to say aloud, and it sends the message by
     itself") the text landed in a chat's message box (WhatsApp and other chats, AI
     chats): Jarvis asks "Send this in WhatsApp: ...?" and, on "allowed, allowed"
     (a design rule), presses Enter there once, after checking the same window and box are
     still in front. Email is never sent (a design rule): it stays ready for him.
"Terminate" (or saying nothing for 15 s) cancels the dictation with Wispr's own cancel
key (Escape).
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import timing, whichbrowser

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

CONFIG = Path(os.environ.get("APPDATA", "")) / "Wispr Flow" / "config.json"
DB = Path(os.environ.get("APPDATA", "")) / "Wispr Flow" / "flow.sqlite"   # its history
HISTORY_WAIT_S = 6.0     # after the paste, how long to wait for Wispr's history row
EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "WisprFlow" / "Wispr Flow.exe"
# The owner's bindings on 2026-11-17, used if the config can't be read.
DEFAULTS = {"ptt": [0xA4, 0x51],                  # Left Alt + Q
            "copy_last_text": [0xA0, 0xA4, 0x58],  # Left Shift + Left Alt + X
            "dismiss": [0x1B]}                      # Escape
SILENCE_S = 3.0          # quiet this long after talking = done
NOTHING_S = 15.0         # nothing said this long after it started = cancel
MAX_S = 300.0            # never record longer than 5 minutes
CF_UNICODETEXT = 13


def bindings() -> dict[str, list[int]]:
    """Wispr Flow's shortcuts as virtual-key codes: {"ptt": [164, 81], ...}."""
    keys = dict(DEFAULTS)
    try:
        prefs = json.loads(CONFIG.read_text(encoding="utf-8"))["prefs"]["user"]["shortcuts"]
        for combo, action in prefs.items():
            if action in keys and keys[action] is DEFAULTS[action]:
                keys[action] = [int(k) for k in combo.split("+")]
    except Exception:
        log.debug("couldn't read Wispr Flow's shortcuts; using the defaults", exc_info=True)
    return keys


def running() -> bool:
    import psutil
    return any((p.info["name"] or "").lower() == "wispr flow.exe"
               for p in psutil.process_iter(["name"]))


def _down(keys: list[int]) -> None:
    from . import inputwatch
    inputwatch.own("key")
    for k in keys:
        user32.keybd_event(k, 0, 0, 0)
        time.sleep(0.02)


def _up(keys: list[int]) -> None:
    for k in reversed(keys):
        user32.keybd_event(k, 0, 2, 0)
        time.sleep(0.02)


def _press(keys: list[int]) -> None:
    """Hold the keys down in order, let go in reverse (one shortcut press)."""
    _down(keys)
    _up(keys)


# The text the last dictation copied (2026-11-18 19:21: "send her the latest text that was
# copied on Wispr Flow" sent those words, not the text). monotonic time.
LAST: dict = {"text": "", "at": -1e9}


def clipboard_seq() -> int:
    return int(user32.GetClipboardSequenceNumber())


def clipboard_text() -> str:
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    for _ in range(10):                          # another app may hold it for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


# What Windows reads next to a copy: 0 in one of the first two keeps it out of Win+V and off his
# other devices. The last is Jarvis's own mark, so that it knows its own copies (jarvis.selected).
KEEP_OUT = ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard")
OWN_MARK = "JarvisTemporaryCopy"


def _clipboard_bytes(*names: str) -> list[bytes | None]:
    """What the clipboard holds in these registered formats; None for one that isn't there."""
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalSize.argtypes, kernel32.GlobalSize.restype = [ctypes.c_void_p], ctypes.c_size_t
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise OSError("another program holds the clipboard")
    out: list[bytes | None] = []
    try:
        for n in names:
            h = user32.GetClipboardData(user32.RegisterClipboardFormatW(n))
            p = kernel32.GlobalLock(h) if h else None
            out.append(ctypes.string_at(p, kernel32.GlobalSize(h)) if p else None)
            if p:
                kernel32.GlobalUnlock(h)
        return out
    finally:
        user32.CloseClipboard()


RICH = ("HTML Format", "Rich Text Format")      # bold, links and tables of a copy


def clipboard_rich() -> dict[str, bytes]:
    """The copy as a web page or Word gives it, {} when it is plain."""
    return {n: b for n, b in zip(RICH, _clipboard_bytes(*RICH)) if b}


def clipboard_kept_out() -> bool:
    """A copy its program wants in no history or on no other device, and not one of Jarvis's own."""
    try:
        mark, *flags = _clipboard_bytes(OWN_MARK, *KEEP_OUT)
    except OSError:
        return True                      # can't tell
    return mark is None and any(f is not None and not any(f[:4]) for f in flags)


def empty_clipboard() -> bool:
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        return bool(user32.EmptyClipboard())
    finally:
        user32.CloseClipboard()


def set_clipboard(text: str, temporary: bool = False, rich: dict[str, bytes] | None = None) -> bool:
    """Put plain text on the clipboard (what Wispr's "copy last transcript" did). temporary: not
    into Win+V and not to his other devices; rich: clipboard_rich() of the same copy (2026-12-25)."""
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = (text + "\0").encode("utf-16-le")
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        ok = bool(user32.SetClipboardData(CF_UNICODETEXT, h))
        more = dict(rich or {}, **{n: b"\0\0\0\0" for n in (*KEEP_OUT, OWN_MARK) if temporary})
        for name, raw in more.items():
            h = kernel32.GlobalAlloc(0x0002, len(raw))
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, raw, len(raw))
            kernel32.GlobalUnlock(h)
            ok = bool(user32.SetClipboardData(user32.RegisterClipboardFormatW(name), h)) and ok
        return ok
    finally:
        user32.CloseClipboard()


def _stamp(dt: datetime) -> str:
    """Wispr's History.timestamp format: "2026-11-20 05:44:04.955 +00:00" (UTC)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000 +00:00")


def history_text(since: datetime, db: Path | None = None) -> str | None:
    """The text of the dictation Wispr Flow recorded after `since`, from its own history
    (read-only; what it pasted). "" when there's none yet, None when it can't be read."""
    db = db or DB
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        log.debug("wispr: couldn't open its history", exc_info=True)
        return None
    try:
        row = con.execute(
            "SELECT pastedText, editedText, formattedText, asrText FROM History "
            "WHERE timestamp >= ? AND COALESCE(status, '') != 'dismissed' "
            "ORDER BY timestamp DESC LIMIT 1", (_stamp(since),)).fetchone()
    except sqlite3.Error:
        log.debug("wispr: couldn't read its history", exc_info=True)
        return None
    finally:
        con.close()
    for t in row or ():
        if t and t.strip():
            return t.strip()
    return ""


# Where a dictation can be sent from with one Enter (rule 6, easier tier: a chat message
# to a person, after "allowed, allowed"; asking an AI chat counts like a search). Sites by
# the address Brave shows (no "https://"), apps by their program.
CHAT_SITES = {"web.whatsapp.com": "WhatsApp", "web.telegram.org": "Telegram",
              "discord.com/channels": "Discord", "app.slack.com": "Slack",
              "teams.microsoft.com": "Teams", "teams.live.com": "Teams",
              "teams.cloud.microsoft": "Teams", "instagram.com/direct": "Instagram",
              "messenger.com": "Messenger", "facebook.com/messages": "Messenger",
              "chatgpt.com": "ChatGPT", "claude.ai": "Claude",
              "gemini.google.com": "Gemini", "perplexity.ai": "Perplexity"}
CHAT_APPS = {"whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp",
             "telegram.exe": "Telegram", "discord.exe": "Discord", "slack.exe": "Slack",
             "ms-teams.exe": "Teams", "teams.exe": "Teams", "signal.exe": "Signal",
             "chatgpt.exe": "ChatGPT", "claude.exe": "Claude"}
# Email is never sent by Jarvis (rule 6, 2026-11-18 11:21): left ready for him.
MAIL_SITES = ("mail.google.com", "outlook.office.com", "outlook.live.com",
              "outlook.cloud.microsoft", "outlook.office365.com")
MAIL_APPS = {"outlook.exe", "olk.exe", "thunderbird.exe"}
BROWSERS = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe",
            "vivaldi.exe"}
whichbrowser.programs(BROWSERS)


def _page(url: str) -> str:
    """"https://www.instagram.com/direct/t/1?x" -> "instagram.com/direct/t/1"."""
    u = (url or "").strip().lower().split("://", 1)[-1].split("?", 1)[0].split("#", 1)[0]
    return u[4:] if u.startswith("www.") else u


def _on_site(url: str, site: str) -> bool:
    page = _page(url)
    host, _, path = site.partition("/")
    page_host = page.split("/", 1)[0]
    if not (page_host == host or page_host.endswith("." + host)):
        return False
    return not path or page.split("/", 1)[-1].startswith(path)


def front_target() -> dict:
    """The window in front and where the cursor is: {"hwnd", "exe", "url", "focus"}."""
    hwnd = int(user32.GetForegroundWindow() or 0)
    out = {"hwnd": hwnd, "exe": "", "url": "", "focus": None}
    try:
        from .control import _exe
        out["exe"] = (_exe(hwnd) or "").lower()
    except Exception:
        log.debug("wispr: couldn't read the front program", exc_info=True)
    if out["exe"] in BROWSERS:
        try:
            import uiautomation as auto
            from .browser import active_url
            out["url"] = active_url(auto.ControlFromHandle(hwnd), wait=0.2) or ""
        except Exception:
            log.debug("wispr: couldn't read the page address", exc_info=True)
    from .agent import focused_info
    out["focus"] = focused_info()
    return out


def chat_app(target: dict) -> str | None:
    """"WhatsApp" when the target is a chat (site or app), None otherwise."""
    if target.get("exe") in BROWSERS:
        return next((name for site, name in CHAT_SITES.items()
                     if _on_site(target.get("url", ""), site)), None)
    return CHAT_APPS.get(target.get("exe", ""))


def is_mail(target: dict) -> bool:
    if target.get("exe") in BROWSERS:
        return any(_on_site(target.get("url", ""), s) for s in MAIL_SITES)
    return target.get("exe", "") in MAIL_APPS


def in_message_box(target: dict) -> bool:
    """The cursor is in a text box of that window that isn't a search box, a password or
    a public post / comment field (those are never sent: rule 6)."""
    from .agent import PUBLIC_CHAT_FIELD, _is_edit, is_search_box
    f, hwnd = target.get("focus"), target.get("hwnd")
    if not _is_edit(f, hwnd) or f.get("password") or is_search_box(f, hwnd):
        return False
    return not PUBLIC_CHAT_FIELD.search(" ".join(str(f.get(k) or "") for k in ("name", "aid")))


VK_RETURN = 0x0D


def send_dictated(target: dict, text: str, app: str, now=None) -> str:
    """After his "allowed, allowed": Enter once in the box Wispr wrote into, only if the
    same window (and page) is in front and the cursor is still in its message box. A
    message he confirmed is always sent, even if he sent the same words before (a design rule).
    """
    now = (now or front_target)()
    if now.get("hwnd") != target.get("hwnd"):
        return f"I didn't send it: {app} isn't in front any more. The text is still there."
    if target.get("url") and chat_app(now) != app:
        return f"I didn't send it: that tab isn't {app} any more. The text is still there."
    if not in_message_box(now):
        return (f"I didn't send it: the cursor isn't in {app}'s message box any more. "
                "The text is still there.")
    _press([VK_RETURN])
    log.info("wispr: sent the dictation in %s (%d characters)", app, len(text))
    return f"Sent in {app}: \"{text}\""


def _wait(cond, seconds: float, step: float = 0.1) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def dictate(listener, cancel=None, say=None, silence_s: float = SILENCE_S,
            nothing_s: float = NOTHING_S, max_s: float = MAX_S) -> str | None:
    """Run one hands-free dictation. listener: needs .speech_watch(on), .last_speech_at
    and .pc_sound.mic_taken(). say(status, text): the island. Returns a message."""
    say = say or (lambda *a: None)
    if listener is None or not hasattr(listener, "speech_watch"):
        return "I can't hear the mic right now, so I can't run Wispr Flow for you."
    if not running():
        if not EXE.exists():
            return "Wispr Flow isn't installed where I expect it."
        say("Wispr Flow", "Starting the app…")
        timing.effect()
        os.startfile(str(EXE))
        if not _wait(running, 15.0, 0.5):
            return "Wispr Flow didn't start."
        time.sleep(3.0)                               # its shortcuts come up after the window
    keys = bindings()
    mic = lambda: (listener.pc_sound.mic_taken() or "").lower().startswith("wispr")  # noqa
    say("Wispr Flow", "Starting hands-free…")
    since = datetime.now(timezone.utc) - timedelta(seconds=3)   # its history row is newer
    _press(keys["ptt"])
    time.sleep(0.15)
    _press(keys["ptt"])                               # double-press = hands-free
    if not _wait(mic, 4.0):
        log.info("wispr: didn't start recording")
        return "Wispr Flow didn't start recording. Try pressing Alt+Q twice."
    log.info("wispr: hands-free recording started")
    t0 = time.monotonic()
    listener.speech_watch(True)
    say("Wispr Flow is listening", "Talk. I'll stop it when you go quiet.")
    how = "quiet"
    try:
        while True:
            time.sleep(0.1)
            now = time.monotonic()
            if cancel is not None and cancel.is_set():
                how = "cancelled"
                break
            if not mic():
                how = "stopped by you"                # he pressed the key himself
                break
            last = listener.last_speech_at
            if last <= t0 and now - t0 >= nothing_s:
                how = "nothing said"
                break
            if last > t0 and now - last >= silence_s:
                break
            if now - t0 >= max_s:
                how = "5 minutes"
                break
    finally:
        listener.speech_watch(False)
    log.info("wispr: recording over (%s) after %.0f s", how, time.monotonic() - t0)
    if how in ("cancelled", "nothing said"):
        _press(keys["dismiss"])                       # Wispr's cancel: nothing is written
        return ("Cancelled the dictation." if how == "cancelled"
                else "I didn't hear anything, so I cancelled Wispr Flow.")
    seq = clipboard_seq()
    if how != "stopped by you":
        _press(keys["ptt"])                           # stop: Wispr writes it out
    say("Wispr Flow", "Writing it out…")
    _wait(lambda: not mic(), 3.0)
    # Wispr pastes through the clipboard when the text is ready: the sign it's in the box.
    pasted = _wait(lambda: clipboard_seq() != seq, 8.0)
    end = time.monotonic() + HISTORY_WAIT_S
    while True:
        text = history_text(since)
        if text or text is None or time.monotonic() >= end:
            break
        time.sleep(0.25)
    target = front_target()
    how_got = "from its history"
    if not text:
        text, how_got = _copy_key_text(keys, target), "with its copy key"
    if not text:
        return ("Wispr Flow wrote it out, but I couldn't read the text back. It's in Wispr "
                "Flow's history.")
    log.info("wispr: got %d characters %s", len(text), how_got)
    LAST.update(text=text, at=time.monotonic())
    if clipboard_text().strip() != text and not set_clipboard(text):
        log.info("wispr: couldn't put the text on the clipboard")
    app = chat_app(target)
    if pasted and app and in_message_box(target):
        from .tools import Confirm
        log.info("wispr: it's in %s's message box; asking to send it", app)
        return Confirm(f"Send this in {app}: \"{text}\"?",
                       lambda: send_dictated(target, text, app), kind="chat")
    if pasted and is_mail(target):
        return (f"It's in the email, and on your clipboard: \"{text}\". "
                "You press Send on email.")
    return f"Copied to your clipboard: \"{text}\""      # whole: the box grows (a design rule)


def _copy_key_text(keys: dict, target: dict) -> str:
    """No history to read: Wispr's "copy last transcript" key, then the clipboard. Never
    with a browser in front: Shift+Alt+X is also one of Brave's tab shortcuts (it
    switched his tab, 2026-11-20)."""
    if target.get("exe") in BROWSERS:
        log.info("wispr: no history and a browser in front; not pressing the copy key")
        return ""
    seq = clipboard_seq()
    _press(keys["copy_last_text"])
    if not _wait(lambda: clipboard_seq() != seq, 2.0):
        time.sleep(1.5)                               # not ready yet: once more
        _press(keys["copy_last_text"])
        if not _wait(lambda: clipboard_seq() != seq, 2.0):
            return ""
    return clipboard_text().strip()
