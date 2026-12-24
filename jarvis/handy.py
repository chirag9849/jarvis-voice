"""Handy dictation by voice, like "open Wispr Flow" (jarvis.wispr).

Design note: "when I say, 'Jarvis, open Wispr Flow,' similarly, I should be able to
say, 'Jarvis, open Handy,' and it does open Handy for the typing thing. When I stop
talking, it identifies and automatically ends the thing."

Handy (%USERPROFILE%\\AppData\\Local\\Handy\\handy.exe, 0.10.2 on 27 Nov) types what
he says with a local model (Qwen3-ASR on his PC). Its settings are in
%APPDATA%\\com.pais.handy\\settings_store.json: the "transcribe" shortcut (his: Left
Alt + E) and how it starts ("hold_or_toggle": a quick tap starts, another tap stops;
"hold": recording while the keys are held). How:
  1. Handy running (else started; it starts hidden in the tray).
  2. tap its shortcut (or hold it, in hold mode); Jarvis sees Handy take the mic
     (pcaudio.mic_taken: "handy" is a dictation app, so Jarvis doesn't wake from it).
  3. the listener watches for speech (Listener.speech_watch); after SILENCE_S of quiet
     once he has talked, tap again (or let go): Handy transcribes and pastes it into the
     box with the cursor, and copies it (his clipboard setting).
  4. the text from Handy's history (history.db, read-only); in a chat's message box
     Jarvis asks "Send this in WhatsApp: ...?" and presses Enter only after "allowed,
     allowed" (a design rule), exactly like Wispr Flow (wispr.send_dictated). Email is never
     sent.
"Terminate" or saying nothing for NOTHING_S cancels with Handy's own cancel key.
Feature module: action `handy {}` by fixed phrases ("open Handy", "start Handy",
"dictate with Handy", "Handy dictation").
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from pathlib import Path

from . import wispr
from . import timing

log = logging.getLogger("jarvis")

ACTIONS = frozenset({"handy"})
DEFAULTS = {"enabled": True}
EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Handy" / "handy.exe"
DATA = Path(os.environ.get("APPDATA", "")) / "com.pais.handy"
SETTINGS = DATA / "settings_store.json"
DB = DATA / "history.db"
SILENCE_S = 3.0          # quiet this long after talking = done (as Wispr Flow)
NOTHING_S = 15.0
MAX_S = 300.0
HISTORY_WAIT_S = 12.0    # a local model: give it time to transcribe

# Handy's key names -> virtual-key codes.
_VK = {"alt_left": 0xA4, "alt_right": 0xA5, "alt": 0x12, "option": 0x12,
       "ctrl_left": 0xA2, "ctrl_right": 0xA3, "ctrl": 0x11, "control": 0x11,
       "shift_left": 0xA0, "shift_right": 0xA1, "shift": 0x10,
       "super": 0x5B, "meta": 0x5B, "win": 0x5B, "cmd": 0x5B, "command": 0x5B,
       "space": 0x20, "escape": 0x1B, "esc": 0x1B, "enter": 0x0D, "return": 0x0D,
       "tab": 0x09, "backspace": 0x08, "insert": 0x2D, "delete": 0x2E, "home": 0x24,
       "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "capslock": 0x14,
       "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}
_VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
_DEFAULT_KEYS = {"transcribe": [0xA4, 0x45], "cancel": [0x1B]}   # Left Alt + E, Escape

_on = False


def enable(cfg: dict | None = None) -> None:
    global _on
    _on = bool((cfg or {}).get("enabled", True))


def disable() -> None:
    global _on
    _on = False


def enabled() -> bool:
    return _on


def keys_of(binding: str) -> list[int] | None:
    """"alt_left+e" -> [0xA4, 0x45]; None for a binding it can't press."""
    out = []
    for part in [p.strip().lower() for p in str(binding or "").split("+") if p.strip()]:
        if part in _VK:
            out.append(_VK[part])
        elif len(part) == 1 and part.isalnum():
            out.append(ord(part.upper()))
        else:
            return None
    return out or None


def settings(path: Path | None = None) -> dict:
    """{"transcribe": [vk...], "cancel": [vk...], "mode": "hold_or_toggle"|"toggle"|"hold"}
    from Handy's own settings, its defaults when they can't be read."""
    out = {"transcribe": list(_DEFAULT_KEYS["transcribe"]),
           "cancel": list(_DEFAULT_KEYS["cancel"]), "mode": "hold_or_toggle"}
    try:
        s = json.loads((path or SETTINGS).read_text(encoding="utf-8"))["settings"]
    except Exception:
        log.debug("handy: couldn't read its settings; its defaults", exc_info=True)
        return out
    b = s.get("bindings") or {}
    for name in ("transcribe", "cancel"):
        keys = keys_of((b.get(name) or {}).get("current_binding", ""))
        if keys:
            out[name] = keys
    out["mode"] = str(s.get("shortcut_activation") or out["mode"]).lower()
    return out


def running() -> bool:
    import psutil
    return any((p.info["name"] or "").lower() == "handy.exe"
               for p in psutil.process_iter(["name"]))


def _down(keys: list[int]) -> None:
    from . import inputwatch
    inputwatch.own("key")
    for k in keys:
        wispr.user32.keybd_event(k, 0, 0, 0)
        time.sleep(0.02)


def _up(keys: list[int]) -> None:
    for k in reversed(keys):
        wispr.user32.keybd_event(k, 0, 2, 0)
        time.sleep(0.02)


def history_text(since: float, db: Path | None = None) -> str | None:
    """The newest transcript Handy wrote at or after `since` (unix seconds), from its own
    history (read-only). "" when there's none yet, None when it can't be read."""
    try:
        con = sqlite3.connect(f"file:{db or DB}?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        return None
    try:
        row = con.execute(
            "SELECT post_processed_text, transcription_text FROM transcription_history "
            "WHERE timestamp >= ? ORDER BY id DESC LIMIT 1", (int(since),)).fetchone()
    except sqlite3.Error:
        log.debug("handy: couldn't read its history", exc_info=True)
        return None
    finally:
        con.close()
    for t in row or ():
        if t and str(t).strip():
            return str(t).strip()
    return ""


def dictate(listener, cancel=None, say=None, silence_s: float = SILENCE_S,
            nothing_s: float = NOTHING_S, max_s: float = MAX_S, clock=time.time):
    """One Handy dictation. listener: .speech_watch(on), .last_speech_at,
    .pc_sound.mic_taken(). Returns a message or a tools.Confirm (send in a chat)."""
    say = say or (lambda *a: None)
    if listener is None or not hasattr(listener, "speech_watch"):
        return "I can't hear the mic right now, so I can't run Handy for you."
    if not running():
        if not EXE.exists():
            return "Handy isn't installed where I expect it."
        say("Handy", "Starting the app…")
        timing.effect()
        os.startfile(str(EXE))
        if not wispr._wait(running, 15.0, 0.5):
            return "Handy didn't start."
        time.sleep(2.0)                               # its shortcut comes up after start
    cfg = settings()
    keys, hold = cfg["transcribe"], cfg["mode"] in ("hold", "push_to_talk", "ptt")
    mic = lambda: (listener.pc_sound.mic_taken() or "").lower().startswith("handy")  # noqa
    say("Handy", "Starting…")
    since = clock() - 2
    if hold:
        _down(keys)
    else:
        _down(keys)
        time.sleep(0.05)                               # a quick tap = toggle
        _up(keys)
    try:
        if not wispr._wait(mic, 4.0):
            log.info("handy: didn't start recording")
            return "Handy didn't start recording. Try its shortcut (Alt+E) once."
        log.info("handy: recording started")
        t0 = time.monotonic()
        listener.speech_watch(True)
        say("Handy is listening", "Talk. I'll stop it when you go quiet.")
        how = "quiet"
        try:
            while True:
                time.sleep(0.1)
                now = time.monotonic()
                if cancel is not None and cancel.is_set():
                    how = "cancelled"
                    break
                if not mic():
                    how = "stopped by you"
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
        log.info("handy: recording over (%s) after %.0f s", how, time.monotonic() - t0)
        if how in ("cancelled", "nothing said"):
            if hold:
                _up(keys)
                hold = False
            _down(cfg["cancel"])
            _up(cfg["cancel"])                         # Handy's cancel: nothing typed
            return ("Cancelled the dictation." if how == "cancelled"
                    else "I didn't hear anything, so I cancelled Handy.")
        seq = wispr.clipboard_seq()
        if hold:
            _up(keys)                                  # let go = stop
            hold = False
        elif how != "stopped by you":
            _down(keys)
            time.sleep(0.05)
            _up(keys)                                  # tap again = stop
    finally:
        if hold:
            _up(keys)                                  # never leave the keys held
    say("Handy", "Writing it out…")
    pasted = wispr._wait(lambda: wispr.clipboard_seq() != seq, HISTORY_WAIT_S)
    end = time.monotonic() + 3.0
    while True:
        text = history_text(since)
        if text or text is None or time.monotonic() >= end:
            break
        time.sleep(0.25)
    if not text:
        return ("Handy is writing it out; I couldn't read the text back. It's in Handy's "
                "history.")
    log.info("handy: got %d characters", len(text))
    wispr.LAST.update(text=text, at=time.monotonic())
    target = wispr.front_target()
    app = wispr.chat_app(target)
    if pasted and app and wispr.in_message_box(target):
        from .tools import Confirm
        log.info("handy: it's in %s's message box; asking to send it", app)
        return Confirm(f"Send this in {app}: \"{text}\"?",
                       lambda: wispr.send_dictated(target, text, app), kind="chat")
    if pasted and wispr.is_mail(target):
        return f"It's in the email: \"{text}\". You press Send on email."
    return f"Handy typed: \"{text}\""


# ---- the words ---------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|please|jarvis|okay|ok|hey|let me|i want to) )*"
_HANDY = r"(?:handy|handi|handie|hendy|handy app)"
_FORMS = [
    rf"(?:open|start|run|launch|turn on|use|fire up|activate) {_HANDY}",
    rf"(?:dictate|type|write|talk|speak)(?: it| this)? (?:with|using|through|in|on|via) {_HANDY}",
    rf"{_HANDY}(?: dictation| typing| mode)?(?: on| chalu karo| kholo)?",
    rf"(?:start )?{_HANDY} (?:dictation|typing)",
]
_RX = [re.compile(rf"^{_POL}(?:{p})(?: please| now| for me)?$") for p in _FORMS]
_NOT = re.compile(r"\b(?:handy (?:man|tool|guide|cam)|come in handy|close|stop|quit|exit|"
                  r"settings|update)\b")


def _norm(text: str) -> str:
    from .commands import normalize
    return normalize(text or "")


def _one(t: str) -> bool:
    return bool(t) and not _NOT.search(t) and any(rx.match(t) for rx in _RX)


def match(text: str, alt: str | None = None):
    if not _on:
        return None
    if not _one(_norm(text)):
        return None
    if alt and alt.strip() and not _one(_norm(alt)) and "hand" not in alt.lower():
        return None                       # the other hearing heard something else
    return "handy", {}


def asks(text: str):
    return match(text)


def plan(name: str, args: dict | None = None):
    from .tools import Plan

    def run():
        from . import progress
        from .tools import Tools
        listener = getattr(Tools, "listener", None)
        cancel = getattr(Tools, "cancel", None)
        app_tools = _TOOLS
        if app_tools is not None:
            listener = getattr(app_tools, "listener", None) or listener
            cancel = getattr(app_tools, "cancel", None) or cancel
        return dictate(listener, cancel, say=progress.say)
    return Plan("Handy  ·  dictation", run)


_TOOLS = None            # the app's Tools (listener, cancel), from enable_all's tools=


def start(hooks=None) -> None:
    global _TOOLS
    app = getattr(hooks, "app", None)
    if app is not None:
        _TOOLS = getattr(app, "tools", None)


def stop() -> None:
    pass


COMMANDS = [
    {"bucket": "chats", "action": "handy", "title": "Dictate with Handy",
     "say": ["open Handy", "start Handy", "dictate with Handy", "Handy dictation"],
     "does": "Starts Handy (your local dictation app), stops it when you go quiet; Handy "
             "types the text where your cursor is. In a chat box Jarvis asks before "
             "sending.",
     "notes": ["free and local", "'terminate' cancels it", "send needs 'allowed, allowed'"]},
]
