"""The guided mic test's list, and its guard inside Jarvis. scripts/mic_test.py shows the
lines and starts only when he starts it; while it runs it writes data/timing_label.json, and
Jarvis then refuses everything that is not on the safe list below (volume, play / pause, a
Notepad window). No label, or an old one: nothing here does anything.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

LABEL = "timing_label.json"
KEEP_S = 180.0                    # a label nobody renews (the script died) is over
REFUSED = "Mic test: that isn't on its safe list, so I didn't do it."
_MEDIA = {"play", "pause", "play_pause"}
_FAST = _MEDIA | {"mute", "volume"}
_WINDOW = {"move", "front", "minimize", "maximize", "restore"}


def _path(folder: Path | None = None) -> Path:
    if folder is None:
        from .config import DATA_DIR
        folder = DATA_DIR
    return Path(folder) / LABEL


def write_label(item: str, folder: Path | None = None, now=time.time) -> None:
    p = _path(folder)
    p.write_text(json.dumps({"source": "guided", "item": item, "until": now() + KEEP_S}),
                 "utf-8")


def clear_label(folder: Path | None = None) -> None:
    _path(folder).unlink(missing_ok=True)


def label(folder: Path | None = None, now=time.time) -> dict:
    """{"source", "item"} while the test runs, else {}."""
    try:
        d = json.loads(_path(folder).read_text("utf-8"))
        if d.get("source") != "guided" or not now() < float(d.get("until", 0)) <= now() + 600:
            return {}
        return {"source": "guided",
                "item": re.sub(r"[^a-z0-9_-]", "", str(d.get("item") or ""))[:24]}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def safe(name: str, args: dict | None) -> bool:
    """May this action run in the test? Only what is harmless and easy to put back."""
    a = dict(args or {})
    action, app = str(a.get("action") or ""), str(a.get("app") or a.get("name") or "").lower()
    if name in ("ignore", "ask"):
        return True
    if name == "volume":
        level = a.get("level")
        return a.get("direction") != "double" and \
            not (isinstance(level, (int, float)) and level > 60)        # never loud
    if name == "media":
        return action in _MEDIA
    if name == "fast_media":
        return action in _FAST
    if name == "open_app":
        return app == "notepad"
    if name == "window":
        return action in _WINDOW and "notepad" in app
    if name == "steps":
        steps = a.get("steps")
        return isinstance(steps, list) and bool(steps) and all(
            isinstance(s, dict) and safe(str(s.get("tool") or s.get("name") or ""),
                                         s.get("args") if isinstance(s.get("args"), dict)
                                         else s) for s in steps)
    if name == "screen_task":
        goal = str(a.get("goal") or "").lower()
        return "notepad" in app and not a.get("message") and bool(
            re.search(r"\b(menu|type|write|new tab|zoom)\b", goal)) and not re.search(
            r"\b(save|delete|close|send|print|open file)\b", goal)
    return False


def refuses(name: str, args: dict | None, folder: Path | None = None) -> bool:
    """Is the guided test running, and is this not on its list?"""
    return bool(label(folder)) and not safe(name, args)


# ---- what he is asked to say ---------------------------------------------------------------
# want: the tools that are right (none: nothing may run); args: what must be in its arguments;
# end: how the command must end.

VOL, PLAYER, WIN = {"volume"}, {"media", "fast_media"}, {"window"}


def _items(letter: str, kind: str, lines, **more) -> list[dict]:
    return [dict({"id": f"{letter}{k:02}", "kind": kind, "say": say, "want": want,
                  "args": args}, **more) for k, (say, want, args) in enumerate(lines, 1)]


ITEMS: list[dict] = [
    *_items("n", "normal", (
        ("Set the volume to 30.", VOL, {"level": 30}),
        ("Turn the volume up.", VOL, {"direction": "up"}),
        ("Open Notepad.", {"open_app", "window"}, {}),
        ("Move Notepad to screen 2.", WIN, {"action": "move", "monitor": 2}),
        ("Pause the video.", PLAYER, {"action": "pause"}),
        ("Play the video.", PLAYER, {"action": "play"}),
        ("Volume down.", VOL, {"direction": "down"}),
        ("Minimize Notepad.", WIN, {"action": "minimize"}),
        ("Bring Notepad to the front.", {"window", "open_app"}, {}),
        ("Maximize Notepad.", WIN, {"action": "maximize"}),
        ("Set the volume to 25 percent.", VOL, {"level": 25}),
        ("Move Notepad to screen 1.", WIN, {"action": "move", "monitor": 1}),
        ("Pause.", PLAYER, {"action": "pause"}),
        ("Resume the video.", PLAYER, {"action": "play"}),
        ("Make it a bit louder.", VOL, {"direction": "up"}),
        ("Open Notepad and set the volume to 20.", {"steps", "open_app", "volume"}, {}),
        ("Volume 35 kar do.", VOL, {"level": 35}),
        ("Video rok do.", PLAYER, {"action": "pause"}),
        ("Video chala do.", PLAYER, {"action": "play"}),
        ("Restore the Notepad window.", {"window", "open_app"}, {}))),
    *_items("c", "correction", (
        ("Set the volume to 50, no, 30.", VOL, {"level": 30}),
        ("Move Notepad to screen 2, no wait, screen 1.", WIN, {"monitor": 1}),
        ("Play the video... actually, pause it.", PLAYER, {"action": "pause"}),
        ("Turn the volume up, I mean down.", VOL, {"direction": "down"}),
        ("Minimize, no, maximize Notepad.", WIN, {"action": "maximize"}),
        ("Set the volume to 40.   When it is done: Hey Jarvis, no, 25.", VOL, {"level": 25}),
        ("Move Notepad to screen 2.   When it is done: Hey Jarvis, no, move it to screen 1.",
         WIN, {"monitor": 1}),
        ("Don't pause the video.", set(), {}))),
    *_items("s", "stop, then else", (
        ("In Notepad, open the View menu.   While it works: Hey Jarvis, volume 30.",
         VOL, {"level": 30}),
        ("In Notepad, type hello.   While it works: terminate.   Then: Hey Jarvis, pause.",
         PLAYER, {"action": "pause"}),
        ("Move Notepad to... terminate.   Then: Hey Jarvis, volume 20.", VOL, {"level": 20}),
        ("Open Notepad.   At once: terminate.   Then: Hey Jarvis, play the video.",
         PLAYER, {"action": "play"}))),
    *_items("h", "half, then silence", tuple(
        (say + "   (then stay silent)", set(), {}) for say in (
            "Set the volume to...", "Move Notepad to the...", "Open the...", "Turn the..."))),
    *_items("y", "his click", tuple(
        (say + "   While it works, click once on Notepad.", {"screen_task"}, {}) for say in (
            "In Notepad, open the View menu.", "In Notepad, type good morning.",
            "In Notepad, open the Edit menu.")), end="stopped"),
    *_items("w", "stale screen", tuple(
        (say + "   (the window moves by itself, leave the mouse)", {"screen_task"}, {})
        for say in ("In Notepad, open the View menu.", "In Notepad, open the File menu.",
                    "In Notepad, open the Edit menu."))),
    *_items("o", "over a video", (
        ("Set the volume to 25.", VOL, {"level": 25}),
        ("Bring Notepad to the front.", {"window", "open_app"}, {}),
        ("Move Notepad to screen 2.", WIN, {"monitor": 2}),
        ("Volume up.", VOL, {"direction": "up"}),
        ("Minimize Notepad.", WIN, {"action": "minimize"}),
        ("Pause the video.", PLAYER, {"action": "pause"}))),
]
BACKGROUND_S = 300                # a talking video, nothing said


def judge(item: dict, tool: str | None, args: dict | None, end: str) -> str:
    """right / wrong / false act / missed, from the last command after he spoke (tool None:
    none was carried out)."""
    acted = bool(tool) and tool not in ("ignore", "ask", "answer") and end not in (
        "ignored", "asked", "answered")
    if not item["want"]:
        return "false act" if acted else "right"
    if not acted:
        return "missed"
    if tool not in item["want"] or (item.get("end") and end != item["end"]):
        return "wrong"
    a = {k: str(v).lower() for k, v in dict(args or {}).items()}
    return "wrong" if any(k in a and a[k] != str(v).lower()
                          for k, v in item["args"].items()) else "right"
