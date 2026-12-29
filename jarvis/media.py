"""What every app is playing or has paused, and play / pause exactly that app.

Why (2026-11-17): Jarvis paused with the global media key, but Windows sends that key
to its "current" media session, which on this PC was a headphone keep-alive app
("Sound Slick keep-alive"), not Netflix or Spotify. So "pause the video" could do
nothing, or a second wake could start the video again. And "Play Netflix" got "I
can't" because the model had no idea Netflix was open and paused.

Windows lists every media session (Spotify, each Brave tab playing Netflix or YouTube,
media players) with its state and title, and can play / pause each one. That API is
WinRT; a small PowerShell helper (media_sessions.ps1) stays open and answers one JSON
line per request, so nothing needs installing. If it fails, callers fall back to the
media key.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import timing, whichbrowser

log = logging.getLogger("jarvis")
SCRIPT = Path(__file__).with_name("media_sessions.ps1")
# Apps whose sessions Jarvis may play or pause. Everything else (like the headphone
# keep-alive) is left alone.
MEDIA_IDS = ("spotify", "brave", "chrome", "msedge", "firefox", "opera", "vlc", "netflix",
             "zune", "music", "mediaplayer", "media.player", "potplayer", "mpc", "wmplayer",
             "primevideo", "hotstar", "youtube", "applemusic",
             # The Apple TV app (AppleInc.AppleTVWin_...!App; jarvis.appletv, 2026-11-21).
             "appletv")
BROWSERS = ("brave", "chrome", "msedge", "firefox", "opera")
# The names Session.matches takes for a site -> its Session.site word.
_SITE_WANTS = {"netflix": "netflix", "prime": "prime video", "prime video": "prime video",
               "amazon prime": "prime video", "hotstar": "hotstar", "jiohotstar": "hotstar",
               "jio hotstar": "hotstar", "jiocinema": "jiocinema"}


@dataclass(frozen=True)
class Session:
    app: str          # Windows' id for the app, e.g. "Spotify.exe", "Brave"
    status: str       # Playing, Paused, Stopped, ...
    title: str
    artist: str = ""
    # Seconds into the item and its length, 0 when the app doesn't say (2026-12-25,
    # jarvis.whenends); not part of which session it is.
    pos: float = field(default=0.0, compare=False)
    length: float = field(default=0.0, compare=False)

    @property
    def playing(self) -> bool:
        return self.status == "Playing"

    @property
    def browser(self) -> bool:
        return any(b in self.app.lower() for b in BROWSERS + (whichbrowser.media_id(),))

    @property
    def site(self) -> str | None:
        """Netflix, Prime Video... for a browser tab; None for YouTube or an app. By the
        site's own session shape only (jarvis.sites.of_session, 2026-11-21): "Netflix",
        "Prime Video: The Boys", and no artist. A YouTube trailer "Squid Game | Netflix"
        (its channel is the artist) is YouTube, not Netflix."""
        if not self.browser:
            return None
        from . import sites
        key = sites.of_session(self.title, self.artist, among=tuple(sites.SESSION_WORDS))
        return sites.SESSION_WORDS.get(key) if key else None

    def label(self) -> str:
        """How the model and the box name it: "Netflix in Brave", "Spotify (Artist -
        Song)", "YouTube in Brave (Video title)"."""
        app = re.sub(r"\.exe$", "", self.app.split("!")[-1]).split(".")[-1] or self.app
        app = {"brave": "Brave", "spotify": "Spotify", "vlc": "VLC", "msedge": "Edge",
               "chrome": "Chrome", "firefox": "Firefox"}.get(app.lower(), app)
        if not whichbrowser.is_brave() and whichbrowser.media_id() in self.app.lower():
            app = whichbrowser.name()         # "Vivaldi.5TZY...", "Chrome.UserData.Profile1"
        if "appletv" in self.app.lower():
            app = "Apple TV"                  # its id ends "!App" (jarvis.appletv)
        if self.browser:
            if self.site:
                return f"{self.site.title()} in {app}"
            return f"YouTube in {app} ({self.title})" if self.title else f"a video in {app}"
        what = " - ".join(x for x in (self.artist, self.title) if x)
        return f"{app} ({what})" if what else app

    def matches(self, want: str) -> bool:
        """Does "netflix" / "spotify" / "youtube" / "vlc" / "music" / "video" mean this?"""
        w = (want or "").lower().strip()
        if not w:
            return True
        if w in ("music", "song", "songs", "spotify"):
            return "spotify" in self.app.lower() or "music" in self.app.lower()
        if w in _SITE_WANTS:
            # The site's own session (Session.site), or its own app ("Netflix" from the
            # Store); never a video whose title only mentions it (2026-11-21).
            return self.site == _SITE_WANTS[w] or w.split()[0] in self.app.lower()
        if w in ("apple tv", "appletv", "apple tv+", "apple tv plus"):
            return "appletv" in self.app.lower()
        if w in ("video", "the video") and "appletv" in self.app.lower():
            return True                       # the Apple TV app plays videos too
        if w in ("youtube", "video", "the video"):
            return self.browser and self.site is None
        if w in ("vlc", "video player", "player"):
            return "vlc" in self.app.lower() or "player" in self.app.lower()
        if w in ("brave", "browser"):
            return self.browser
        return w in self.app.lower() or w in self.title.lower()


class MediaSessions:
    START_TIMEOUT_S = 10.0
    TIMEOUT_S = 4.0

    def __init__(self, script: Path = SCRIPT):
        self.script = script
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._fresh = False

    # ---- the helper process ---------------------------------------------------------

    def _start(self) -> None:
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(self.script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            from .brain import _kill_with_parent   # closes with Jarvis (a design rule)
            _kill_with_parent(self._proc)
        except Exception:
            log.debug("couldn't tie the media helper to Jarvis", exc_info=True)
        self._lines = queue.Queue()
        proc, lines = self._proc, self._lines

        def read() -> None:
            for line in proc.stdout:
                lines.put(line)
        threading.Thread(target=read, daemon=True, name="media-helper").start()
        self._fresh = True

    def _ask(self, req: dict) -> dict:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            timeout = self.START_TIMEOUT_S if self._fresh else self.TIMEOUT_S
            while not self._lines.empty():          # a late answer to an earlier request
                self._lines.get_nowait()
            try:
                self._proc.stdin.write(json.dumps(req) + "\n")
                self._proc.stdin.flush()
                line = self._lines.get(timeout=timeout)
            except Exception as e:
                self.close()                        # stuck or gone: start fresh next time
                raise RuntimeError(f"media helper didn't answer ({e.__class__.__name__})")
            self._fresh = False
        return json.loads(line.lstrip("﻿"))

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    # ---- what's there -------------------------------------------------------------------

    def sessions(self) -> list[Session]:
        """Media apps' sessions (the keep-alive and other non-media apps left out)."""
        res = self._ask({"cmd": "list"})
        if not res.get("ok"):
            raise RuntimeError(res.get("error", "media list failed"))
        items = res.get("sessions") or []
        if isinstance(items, dict):
            items = [items]
        out = []
        for d in items:
            s = Session(str(d.get("app", "")), str(d.get("status", "")),
                        str(d.get("title", "") or ""), str(d.get("artist", "") or ""),
                        float(d.get("pos") or 0), float(d.get("len") or 0))
            if any(m in s.app.lower() for m in MEDIA_IDS + (whichbrowser.media_id(),)):
                out.append(s)
        return out

    def summary(self) -> str:
        """One line for the AI model, e.g. "Playing: Netflix in Brave. Paused: Spotify
        (Don Toliver - You)." Empty if nothing is playing or paused."""
        ss = self.sessions()
        playing = [s.label() for s in ss if s.playing]
        paused = [s.label() for s in ss if s.status == "Paused"]
        parts = []
        if playing:
            parts.append("Playing: " + "; ".join(playing) + ".")
        if paused:
            parts.append("Paused: " + "; ".join(paused) + ".")
        return " ".join(parts)

    # ---- acting -----------------------------------------------------------------------------

    def act(self, cmd: str, s: Session) -> bool:
        timing.effect()
        res = self._ask({"cmd": cmd, "app": s.app, "title": s.title})
        if not res.get("ok"):
            log.info("media: %s %s didn't work (%s)", cmd, s.label(), res.get("error", "no"))
        return bool(res.get("ok"))

    def pause(self, sessions: list[Session]) -> int:
        """Pause these and remember them, so a later "play" means them (review
        2026-11-17: after "pause the video", "play" resumed an older pause instead)."""
        global _paused_by_jarvis
        done = [s for s in sessions if self.act("pause", s)]
        if done:
            _paused_by_jarvis = (time.monotonic(), {(s.app, s.title) for s in done})
        return len(done)

    def pause_playing(self, want: str = "") -> list[Session]:
        """Pause every media app that's playing (or just the one named). Returns what
        was paused, so it can be resumed exactly."""
        global _paused_by_jarvis
        done = []
        for s in self.sessions():
            if s.playing and s.matches(want) and self.act("pause", s):
                done.append(s)
        if done:
            _paused_by_jarvis = (time.monotonic(), {(s.app, s.title) for s in done})
        return done

    def resume(self, paused: list[Session]) -> int:
        """Play these again (what an earlier pause_playing paused), if still paused."""
        now = {(s.app, s.title): s for s in self.sessions()}
        n = 0
        for s in paused:
            cur = now.get((s.app, s.title))
            if cur is None:                    # another title now: only when it can't be another video
                same = [x for x in now.values() if x.app == s.app]
                cur = same[0] if len(same) == 1 else None
            if cur is not None and cur.status == "Paused" and self.act("play", cur):
                n += 1
        return n


_shared: MediaSessions | None = None
_paused_by_jarvis: tuple[float, set] = (0.0, set())
REMEMBER_PAUSED_S = 30 * 60


def _sounds(s: Session) -> bool | None:
    """Is that program making sound over the next second? None: can't tell (a browser's sound
    can be any other tab's)."""
    from .control import PLAYING
    from .pcaudio import process_peak
    app = s.app.lower()
    exe = "" if s.browser else "spotify.exe" if "spotify" in app else app if app.endswith(".exe") else ""
    try:
        return process_peak((exe,), 1.0) > PLAYING if exe else None
    except Exception:
        log.debug("media: couldn't hear %s", exe, exc_info=True)
        return None


def _not_yet(ms, status: str, sessions: list[Session], stop=None) -> list[Session]:
    """Which of these still aren't "Playing" / "Paused" some 2 s after they were told to
    (2026-12-25: Windows' yes only means the app got the message). One that is no longer
    listed, or a list that can't be read, isn't called a failure. The list can also be late
    (Netflix's is), and a wrong complaint is worse than none: only a program that is still
    heard is told. Silence proves nothing (a quiet song, Spotify waking up)."""
    left = {(s.app, s.title): s for s in sessions}
    other = {"Paused": "Playing", "Playing": "Paused"}[status]
    # A browser is never complained about, so the next command doesn't wait for its late list.
    end = time.monotonic() + (0.5 if all(s.browser for s in sessions) else 2.0)
    for i in range(20):
        if stop is not None and stop.is_set():      # "terminate": nothing looked at, nothing said
            timing.saw(None)
            return []
        if i:
            if time.monotonic() > end:
                break
            time.sleep(0.1)
        try:
            now = {(s.app, s.title, s.status) for s in ms.sessions()}
        except Exception:
            log.info("media: couldn't look whether it worked", exc_info=True)
            return []
        left = {k: s for k, s in left.items() if (*k, other) in now}
        if not left:
            # 2026-12-25: one that is gone from the list wasn't seen to obey.
            timing.saw(True if all((s.app, s.title, status) in now for s in sessions) else None)
            return []
    sure = []
    if other == "Playing":
        heard = {k for k, s in left.items() if _sounds(s)}
        try:
            every = [(s.app, s.title) for s in ms.sessions() if s.status == other]
        except Exception:
            every = []
        # Two of one program play: the sound can be the other one's.
        sure = [s for k, s in left.items() if k in heard and [e for e in every if e[0] == k[0]] == [k]]
    timing.saw(False if sure else None)
    return sure


def pause_checked(ms, sessions: list[Session], stop=None) -> str | None:
    """Pause these and look whether they did: the line for the box when not."""
    if ms.pause(sessions) != len(sessions):
        return "Couldn't pause it."
    on = _not_yet(ms, "Paused", sessions, stop)
    return f"{', '.join(s.label() for s in on)} didn't pause." if on else None


def play_checked(ms, s: Session, stop=None) -> str | None:
    """Play this one (not a browser's: browser.play_session looks itself). Whether it did goes
    to the timing log only: that it did not can't be told from a late list."""
    if not ms.act("play", s):
        return "Couldn't start it."
    _not_yet(ms, "Playing", [s], stop)
    return None


def recently_paused() -> set:
    """(app, title) of what Jarvis paused in the last 30 minutes: "play" means that."""
    at, which = _paused_by_jarvis
    return which if time.monotonic() - at < REMEMBER_PAUSED_S else set()


def shared() -> MediaSessions:
    global _shared
    if _shared is None:
        _shared = MediaSessions()
    return _shared


def warm_up() -> None:
    """Start the helper in the background (loading WinRT takes ~1 s), and load the page reader, whose
    first import (~0.9 s) made the first "play the second one" miss its look at the page."""
    def go() -> None:
        try:
            t = time.monotonic()
            shared().sessions()
            log.info("media sessions ready in %.1f s", time.monotonic() - t)
        except Exception:
            log.warning("media sessions unavailable; using the media keys", exc_info=True)
        from . import control_hands  # noqa: F401
    threading.Thread(target=go, daemon=True, name="media-warmup").start()
