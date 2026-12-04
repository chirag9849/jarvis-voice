"""Refresh Jarvis's name dictionary, data/vocab.json (design note: "go through
my YouTube subscriptions, note down all the names ... For Spotify also ... liked songs
... the top 200, 300 songs and the latest 200, 300, just the names").

Read-only, through Windows UI Automation (no web API, no screenshots):
- YouTube: youtube.com/feed/channels in Brave (signed in there), scrolled with the End
  key inside that tab until the list stops growing; the tab is closed afterwards.
- Spotify desktop (jarvis.spotify's read-only helpers): the latest 300 of Liked Songs
  (newest first) and up to 300 top songs ("Your All-Time Top Songs", then any "Your
  Top Songs 20xx" / "On Repeat" in his library), title + artists, rows read from the
  track grid while its page scrolls by UI Automation, Spotify left behind his windows.
  Never Play, like, follow or anything that changes something: only library rows
  (opens the page) and "Go back" are invoked. If Spotify wasn't running it is closed
  again; if it was, it goes back to its page (what plays is never touched).

  .venv\\Scripts\\python scripts\\refresh_vocab.py            # both
  .venv\\Scripts\\python scripts\\refresh_vocab.py --only youtube --limit 20   # smoke test
  --out <file> writes somewhere else (default data/vocab.json). A step that fails keeps
  the old file's section and says so.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

VK_END, VK_PGDN, VK_HOME = 0x23, 0x22, 0x24
BRAVE_DEFAULT = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
SUBS_URL = "https://www.youtube.com/feed/channels"


def say(*a) -> None:
    try:
        print(*a, flush=True)
    except Exception:
        pass


# ---- YouTube ------------------------------------------------------------------------

_LINK = re.compile(r"@[\w.\-]+")


def _channels_in(doc) -> list[tuple[str, str]]:
    """(name, handle) of each channel row on the subscriptions page: a link whose
    children hold the name and a "@handle" text."""
    import uiautomation as auto
    out, seen = [], set()
    for c, _ in auto.WalkControl(doc, maxDepth=40):
        if c.ControlTypeName != "HyperlinkControl" or not _LINK.search(c.Name or ""):
            continue
        name = handle = ""
        for t, _ in auto.WalkControl(c, maxDepth=8):
            if t.ControlTypeName != "TextControl" or not t.Name:
                continue
            if t.Name.startswith("@") and not handle:
                handle = t.Name.strip()
            elif not name and not t.Name.startswith("@") and t.Name.strip() != "•":
                name = t.Name.strip()
        if name and handle and handle.lower() not in seen:
            seen.add(handle.lower())
            out.append((name, handle))
    return out


def _youtube_doc(win):
    import uiautomation as auto
    for c, _ in auto.WalkControl(win, maxDepth=25):
        if c.ControlTypeName == "DocumentControl" and "YouTube" in (c.Name or ""):
            return c
    return None


def collect_youtube(limit: int = 0, brave: str = BRAVE_DEFAULT) -> list[dict]:
    from jarvis import browser
    from jarvis.winfocus import app_windows
    wins = app_windows("brave.exe")
    if not (wins and "youtube.com/feed/channels" in browser.active_url(wins[0])):
        browser.open_page(brave, SUBS_URL)
    win = doc = None
    for _ in range(40):
        time.sleep(0.5)
        wins = app_windows("brave.exe")
        win = wins[0] if wins else None
        if win is not None and "youtube.com/feed/channels" in browser.active_url(win):
            doc = _youtube_doc(win)
            if doc is not None and _channels_in(doc):
                break
    if doc is None:
        raise RuntimeError("the subscriptions page didn't come up in Brave")
    try:
        found, still = [], 0
        while still < 4:
            rows = _channels_in(doc)
            if limit and len(rows) >= limit:
                found = rows[:limit]
                break
            if len(rows) > len(found):
                found, still = rows, 0
            else:
                still += 1
            if not browser._press_page_key(win, VK_END):
                say("  Brave isn't in front; stopping the scroll here")
                break
            time.sleep(1.2)
            doc = _youtube_doc(win) or doc
        say(f"  YouTube: {len(found)} channels")
        return [{"name": n, "handle": h} for n, h in found]
    finally:
        _close_tab(win)


def _close_tab(win) -> None:
    """Close the subscriptions tab this script opened (only if it is the one showing)."""
    from jarvis import browser
    user32 = ctypes.windll.user32
    try:
        if "youtube.com/feed/channels" not in browser.active_url(win):
            say("  the subscriptions tab isn't showing; left open")
            return
        browser._bring_up(win)
        if user32.GetForegroundWindow() != win.NativeWindowHandle:
            say("  couldn't close the tab (Brave not in front)")
            return
        user32.keybd_event(0x11, 0, 0, 0)          # ctrl+w on that tab
        user32.keybd_event(0x57, 0, 0, 0)
        user32.keybd_event(0x57, 0, 2, 0)
        user32.keybd_event(0x11, 0, 2, 0)
    except Exception as e:
        say(f"  couldn't close the tab: {e}")


# ---- Spotify --------------------------------------------------------------------------

def _spotify_running() -> bool:
    import psutil
    return any((p.info["name"] or "").lower() == "spotify.exe"
               for p in psutil.process_iter(["name"]))


def _open_uri(uri: str) -> None:
    os.startfile(uri)


# 2026-11-18 06:16 this part found nothing. Read live 10:26-10:32 (read-only) why: it
# took the first grid in the window, which is the "Your Library" sidebar (it comes
# first), not the song list; it read the web player's row layout (title = first link;
# in the desktop app the title is plain text and the links are the artists and the
# album); it only listed the top playlists, never opened them; it scrolled with the
# grid's own ScrollPattern (the grid doesn't scroll, an ancestor does) or ScrollIntoView
# (does nothing while Spotify is behind other windows); and it looked 3 s after a cold
# start (the page took 6.3 s to fill; before that the window has ~140 empty controls).
# Now jarvis.spotify's read-only helpers do it with Spotify left in the background.

def _front() -> int:
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def _give_back(front: int) -> None:
    """Put the window that was in front back in front (if it still exists)."""
    from jarvis.winfocus import bring_to_front
    user32 = ctypes.windll.user32
    try:
        if front and user32.IsWindow(front) and user32.GetForegroundWindow() != front:
            bring_to_front(front)
    except Exception as e:
        say(f"  couldn't put the front window back: {e}")


def _wait_for(get, timeout: float, sleep, clock, step: float = 0.25):
    end = clock() + timeout
    while True:
        try:
            v = get()
        except Exception:
            v = None
        if v:
            return v
        if clock() >= end:
            return None
        sleep(step)


def _clean_track(t: dict) -> dict:
    return {"title": t["title"], "artists": list(t.get("artists", []))}


def _note_rows(out: dict, label: str, rep: dict) -> None:
    """Rows a list read left out, in the notes (read_tracks' report)."""
    if rep.get("skipped"):
        out["notes"].append(f"{label}: {len(rep['skipped'])} rows are no longer songs on "
                            f"Spotify (no title), left out")
    if rep.get("missing"):
        out["notes"].append(f"{label}: {len(rep['missing'])} rows never seen while "
                            f"scrolling (positions {rep['missing'][:8]})")


def _top_order(name: str) -> tuple:
    """All-Time first, then "Your Top Songs 20xx" newest year first, then On Repeat."""
    m = re.match(r"Your Top Songs (20\d\d)", name)
    if name.startswith("Your All-Time Top Songs"):
        return (0, 0)
    if m:
        return (1, -int(m.group(1)))
    return (2, name)


def _kill_spotify() -> None:
    subprocess.run(["taskkill", "/IM", "Spotify.exe", "/F"], capture_output=True)


def _start_spotify(sp, sleep, clock, page_wait: float):
    """Start Spotify on Liked Songs; (window, page) once its page is readable, else
    (window or None, ""). Nothing may take the focus from Spotify while it starts:
    giving the focus back at once left its page empty (only the CEF frame's ~140
    controls) for 30 s+ in 3 of 3 cold starts on 2026-11-18 10:36-10:38, even after
    bringing it forward again; left alone it filled in 6-9 s (2 of 2). Spotify takes the
    front itself ~2.5 s after starting anyway."""
    _open_uri(sp.LIKED_URI)
    win = _wait_for(sp._spotify_window, 20.0, sleep, clock)
    if win is None:
        return None, ""

    def page():
        w = sp._spotify_window()
        return sp.current_page(w) if w is not None else ""
    found = _wait_for(page, page_wait, sleep, clock, step=0.5) or ""
    return sp._spotify_window() or win, found


def collect_spotify(top_n: int = 300, recent_n: int = 300, *, sleep=time.sleep,
                    clock=time.monotonic, page_wait: float = 25.0) -> dict:
    """His latest liked songs (Liked Songs, "Recently added" = newest first) and his top
    songs ("Your All-Time Top Songs", then any "Your Top Songs 20xx" / "On Repeat" in
    his library), title + artists, read-only. A running Spotify stays behind his
    windows the whole time (nothing is clicked, typed or brought up); it goes back to
    its page and scroll, and what plays is never touched (checked before / after). A
    Spotify that wasn't running is started (it comes to the front while it loads, ~6-9
    s; then the window that was in front is put back) and closed again at the end."""
    from jarvis import spotify as sp
    out = {"spotify_top": [], "spotify_recent": [], "notes": []}
    front = _front()
    was_running = _spotify_running() or sp._spotify_window() is not None
    before = ""
    start_page = ""
    moves = 0
    win = None
    try:
        if was_running:
            win = sp._spotify_window()
            if win is None:
                raise RuntimeError("Spotify runs but its window isn't there (in the tray?)")
            before = sp.state()
            start_page = _wait_for(lambda: sp.current_page(win), 5.0, sleep, clock) or ""
            if not start_page:
                raise RuntimeError("Spotify's page isn't readable (minimized?); left as it is")
        else:
            win, start_page = _start_spotify(sp, sleep, clock, page_wait)
            if win is not None and not start_page:         # second try: start it again
                out["notes"].append("Spotify's page stayed empty; started it again")
                _kill_spotify()
                sleep(2.0)
                win, start_page = _start_spotify(sp, sleep, clock, page_wait)
            _give_back(front)
            if win is None:
                raise RuntimeError("Spotify's window didn't come up")
            if not start_page:
                raise RuntimeError("Spotify's page wasn't readable after two starts")
            before = sp.state()
        # Liked Songs, newest first
        if start_page != "Liked Songs":
            if sp.open_from_library(win, sp.LIKED, sleep=sleep):
                moves += 1
            else:                                  # library hidden: the link, in front
                from jarvis.winfocus import bring_to_front
                bring_to_front(win.NativeWindowHandle)
                sleep(0.3)
                _open_uri(sp.LIKED_URI)
                moves += 1
                out["notes"].append("Liked Songs opened by its link (not in the library)")
        if sp.wait_page(win, "Liked Songs", 10.0, sleep, clock) is None:
            _give_back(front)
            out["notes"].append("Liked Songs didn't open")
        else:
            _give_back(front)
            order = sp.sort_order(win)
            if order and order != "Recently added":
                out["notes"].append(f"Liked Songs is sorted by '{order}', not newest "
                                    f"first: these are its first {recent_n}")
            rep: dict = {}
            out["spotify_recent"] = [_clean_track(t) for t in sp.read_tracks(
                win, "Liked Songs", recent_n, sleep=sleep, report=rep)]
            _note_rows(out, "Liked Songs", rep)
            say(f"  Spotify Liked Songs: {len(out['spotify_recent'])} songs")
        # top songs
        lists = sorted({n for n in sp.library_names(win, sleep=sleep)
                        if sp.TOP_LISTS.match(n)}, key=_top_order)
        out["notes"].append("top lists in the library: " + (
            ", ".join(sp.TOP_LISTS.match(n).group(0) for n in lists) or "none"))
        tops: list[dict] = []
        seen: set = set()
        for row_name in lists:
            if len(tops) >= top_n:
                break
            title = sp.TOP_LISTS.match(row_name).group(0)
            if not sp.open_from_library(win, "^" + re.escape(row_name) + "$", sleep=sleep):
                out["notes"].append(f"couldn't open '{title}'")
                continue
            moves += 1
            if sp.wait_page(win, title, 10.0, sleep, clock) is None:
                out["notes"].append(f"'{title}' didn't open")
                continue
            rep = {}
            got = sp.read_tracks(win, title, top_n - len(tops), sleep=sleep, report=rep)
            _note_rows(out, title, rep)
            for t in got:
                k = (t["title"].lower(), tuple(a.lower() for a in t["artists"]))
                if k not in seen:
                    seen.add(k)
                    tops.append(_clean_track(t))
            say(f"  Spotify {title}: {len(got)} songs")
        out["spotify_top"] = tops
        return out
    finally:
        try:
            if was_running and moves and start_page and win is not None:
                for _ in range(moves):
                    if sp.current_page(win) == start_page:
                        break
                    sp.go_back(win)
                    sleep(0.6)
                if sp.current_page(win) != start_page:
                    out["notes"].append(f"Spotify wasn't back on '{start_page}'")
            after = sp.state()
            if before and after != before:
                out["notes"].append(f"playback changed?! before: {before} after: {after}")
            if not was_running:
                if after.startswith("Spotify is playing"):
                    out["notes"].append("Spotify is playing now, so it was left open")
                else:
                    _kill_spotify()
        finally:
            _give_back(front)


# ---- the file -------------------------------------------------------------------------

def merge(old: dict, new: dict) -> dict:
    """New sections replace old ones; sections that failed keep the old data."""
    out = dict(old or {})
    for k, v in new.items():
        if v:
            out[k] = v
    out["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    artists: list[str] = []
    seen = set()
    for t in out.get("spotify_top", []) + out.get("spotify_recent", []):
        for a in t.get("artists", []):
            if a.lower() not in seen:
                seen.add(a.lower())
                artists.append(a)
    if artists:
        out["spotify_artists"] = artists
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=("youtube", "spotify"))
    ap.add_argument("--limit", type=int, default=0, help="smoke test: stop after N")
    ap.add_argument("--out", default=str(ROOT / "data" / "vocab.json"))
    ap.add_argument("--pause", action="store_true", help="wait for Enter (the shortcut)")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    out = Path(a.out)
    old = {}
    if out.exists():
        try:
            old = json.loads(out.read_text(encoding="utf-8"))
        except ValueError:
            old = {}
    new: dict = {}
    if a.only in (None, "youtube"):
        try:
            new["youtube_channels"] = collect_youtube(a.limit)
        except Exception as e:
            say(f"YouTube failed: {e}")
    if a.only in (None, "spotify"):
        try:
            n = a.limit or 300
            sp = collect_spotify(n, n)
            new["spotify_top"] = sp["spotify_top"]
            new["spotify_recent"] = sp["spotify_recent"]
            for note in sp["notes"]:
                say("  " + note)
        except Exception as e:
            say(f"Spotify failed: {e}")
    data = merge(old, new)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"wrote {out}: {len(data.get('youtube_channels', []))} channels, "
        f"{len(data.get('spotify_top', []))} top songs, "
        f"{len(data.get('spotify_recent', []))} liked songs. Jarvis reads it at once.")
    if a.pause:
        try:
            input("Press Enter to close.")
        except EOFError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
