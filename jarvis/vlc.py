"""What VLC played, for "next episode" (2026-12-25): it only knew files Jarvis itself had
opened, and he opens most episodes by hand. VLC's open window names the file; its own
recent list (vlc-qt-interface.ini, newest first) covers a closed VLC. Read only.

Also what it plays now, for "when this ends" (jarvis.whenends, 2026-12-25). From VLC 3's
source (qt/input_manager.cpp, qt/recents.cpp, playlist/thread.c): the title is "<name> - VLC
media player" while a file is loaded, playing or paused, full screen or minimised alike, and
plain "VLC media player" once it stopped or ended (also with "play and stop"; "play and exit"
closes VLC). Repeat and "play and pause" keep the title, so that end is never seen. The next
file's title replaces the old one at once, and VLC then saves where the old one was left."""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote

INI = Path(os.environ.get("APPDATA", "")) / "vlc" / "vlc-qt-interface.ini"
_SUFFIX = " - VLC media player"
APP = "vlc.exe"            # Session.app of what `sessions` returns


def window_title() -> str:
    """What an open VLC window says it has ("" = no VLC, or nothing loaded)."""
    try:
        from .winfocus import top_windows
        return next((t[:-len(_SUFFIX)] for _, _, t in top_windows() if t.endswith(_SUFFIX)), "")
    except Exception:
        return ""


def recents() -> tuple[list[str], float]:
    """(VLC's recent local files, newest first; when VLC last wrote the list)."""
    try:
        text, at = INI.read_text(encoding="utf-8", errors="replace"), INI.stat().st_mtime
    except OSError:
        return [], 0.0
    m = re.search(r"^\[RecentsMRL\]\s*\nlist=(.*)$", text, re.M)
    out = []
    for quoted, bare in re.findall(r'"([^"]*)"|([^,"]+)', m[1] if m else ""):
        mrl = (quoted or bare).strip()
        if mrl.startswith("file:///"):
            out.append(unquote(mrl[len("file:///"):]).replace("/", os.sep))
    return out, at


def sessions() -> list:
    """One media Session for each running VLC. Status: Stopped (nothing loaded), Playing (it
    makes sound) or Quiet (paused, muted or a silent scene: can't tell). No title and not
    Stopped: no window to read (in the tray, on another desktop)."""
    import psutil
    pids = [p.pid for p in psutil.process_iter(["name"])
            if (p.info["name"] or "").lower() == APP]
    if not pids:
        return []
    from .control import player_playing
    from .media import Session
    from .winfocus import top_windows
    windows, out, heard = top_windows(), [], None
    for pid in pids:
        titles = [t for _, p, t in windows if p == pid]
        title = next((t[:-len(_SUFFIX)] for t in titles if t.endswith(_SUFFIX)), "")
        if not title and _SUFFIX[3:] in titles:
            out.append(Session(APP, "Stopped", ""))
            continue
        if heard is None:
            heard = player_playing(1.0, (APP,))
        out.append(Session(APP, "Playing" if heard else "Quiet", title))
    return out


def finished(title: str) -> bool:
    """Did the file of that name play to its end before the one VLC has now? Only when VLC's
    own list proves it: a newer file on top, this one right under it, left at 0 (VLC saves a
    place only between 5% and 95% of a file)."""
    try:
        text = INI.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    m = re.search(r"^\[RecentsMRL\]\s*\nlist=(.*)\ntimes=(.*)$", text, re.M)
    if not m:
        return False
    names = [unquote((q or b).strip()).rsplit("/", 1)[-1].strip()
             for q, b in re.findall(r'"([^"]*)"|([^,"]+)', m[1]) if (q or b).strip()]
    times = [t.strip() for t in m[2].split(",")]
    return len(names) > 1 and len(times) == len(names) and names[0] != title and \
        names[1] == title and times[1] == "0"
