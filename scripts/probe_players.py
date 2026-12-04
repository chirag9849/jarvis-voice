"""Read-only look at the video players as Jarvis sees them right now (owner item 5,
2026-11-20: the fast lane for basic commands on Netflix, Prime Video, JioHotstar, VLC,
YouTube and Spotify).

Lists, without pressing, clicking, focusing or capturing anything:
  - Windows' media sessions (app id, state, title shape), through a media helper of its
    own (jarvis.media.MediaSessions, closed at the end)
  - Brave's tabs (titles; the address only of the tab showing in each window, read from
    the address bar's text), which site jarvis.fastlane makes of each
  - the window in front (program, title) and what jarvis.fastlane.snapshot() makes of
    it, with how long the snapshot took (it runs on every command that reaches the lane)
  - whether a video player (VLC...) has a window open

    .venv\\Scripts\\python scripts\\probe_players.py [--full] [--times 5]

Titles are shortened to their shape ("<12 chars> - Prime Video") unless --full.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def shape(title: str, full: bool) -> str:
    """Keep the site words, hide the rest's content (only its length)."""
    if full or not title:
        return title
    keep = re.compile(r"(?i)(\s+-\s+)?(youtube|netflix|prime video|primevideo|amazon\.?\w*|"
                      r"jiohotstar|hotstar|disney\+?|brave|audio playing|playing audio|"
                      r"memory usage|part of group|watch|spotify)")
    out, last = [], 0
    for m in keep.finditer(title):
        gap = title[last:m.start()]
        if gap.strip():
            out.append(f"<{len(gap.strip())} chars>")
        out.append(m.group(0))
        last = m.end()
    tail = title[last:]
    if tail.strip():
        out.append(f"<{len(tail.strip())} chars>")
    return " ".join(x.strip() for x in out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="show whole titles")
    ap.add_argument("--times", type=int, default=5, help="snapshot timing runs")
    a = ap.parse_args()

    from jarvis import browser, control, fastlane, media
    from jarvis.browser import active_url
    from jarvis.winfocus import app_windows

    fastlane.enable()
    brave_titles = [t for _, e, t in fastlane._top_windows() if e == "brave.exe"]
    print("== Windows media sessions ==")
    ms = media.MediaSessions()
    try:
        t = time.perf_counter()
        raw = ms._ask({"cmd": "list"})
        print(f"(first list {1000 * (time.perf_counter() - t):.0f} ms, starts the helper)")
        items = raw.get("sessions") or []
        if isinstance(items, dict):
            items = [items]
        for d in items:
            s = media.Session(str(d.get("app", "")), str(d.get("status", "")),
                              str(d.get("title", "") or ""), str(d.get("artist", "") or ""))
            kept = any(m in s.app.lower() for m in media.MEDIA_IDS)
            print(f"  app={s.app!r} status={s.status} kept={kept} media.site={s.site!r} "
                  f"fastlane.site={fastlane.session_site(s, brave_titles)!r}")
            print(f"     title={shape(s.title, a.full)!r} artist={shape(s.artist, a.full)!r}")
        times = []
        for _ in range(3):
            t = time.perf_counter()
            ms.sessions()
            times.append(1000 * (time.perf_counter() - t))
        print(f"(warm list: {', '.join(f'{x:.0f}' for x in times)} ms)")
    except Exception as e:
        print("  media sessions unreadable:", e)
    finally:
        ms.close()

    print("\n== Brave tabs ==")
    import uiautomation as auto
    for z, win in enumerate(app_windows("brave.exe")):
        print(f" window {z}: {shape(win.Name or '', a.full)!r}")
        try:
            url = active_url(win, wait=0.3)
            print(f"   showing tab's address: {url if a.full else browser.site_url(url)!r}")
        except Exception as e:
            print("   address unreadable:", e)
        try:
            for ctrl, _ in auto.WalkControl(win, maxDepth=14):
                if ctrl.ControlTypeName != "TabItemControl":
                    continue
                name = ctrl.Name or ""
                try:
                    sel = bool(ctrl.GetSelectionItemPattern().IsSelected)
                except Exception:
                    sel = False
                site = control.site_of_title(name)
                if site or a.full:
                    print(f"   {'*' if sel else ' '} {shape(name, a.full)!r} -> {site!r}")
        except Exception as e:
            print("   tabs unreadable:", e)

    print("\n== In front ==")
    fg = control.user32.GetForegroundWindow()
    print(f"  {control._exe(fg)!r} {shape(control._title(fg), a.full)!r}")
    print("\n== Video players ==")
    for exe in control.PLAYERS:
        wins = app_windows(exe)
        if wins:
            print(f"  {exe}: {len(wins)} window(s)")

    print("\n== fastlane.snapshot() ==")
    media.shared().sessions()                     # the shared helper, warm as in Jarvis
    times, snap = [], None
    for _ in range(max(1, a.times)):
        t = time.perf_counter()
        snap = fastlane.snapshot()
        times.append(1000 * (time.perf_counter() - t))
    print(f"  {', '.join(f'{x:.0f}' for x in times)} ms")
    if snap is not None:
        print(f"  front_exe={snap.front_exe!r} front_site={snap.front_site!r} "
              f"url_site={browser.site_url(snap.url)!r}")
        for s in snap.sessions:
            print(f"  session {s.site!r} playing={s.playing} paused={s.paused} "
                  f"title={shape(s.title, a.full)!r}")
    media.shared().close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
