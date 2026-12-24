"""The real PC under control mode's World (jarvis/control_world.py, part B, 2026-12-22): every
call goes through the code Jarvis already has, with its checks: livestate (what is open),
wincontrol (tabs, closing, what is never closed), winfocus, control (screens, keys, players),
browser, tools.Tools (opening, playing, searching, volume), files, media, timers.

Nothing here decides anything: World does. A sentence returned by an action is a reason it
didn't work; Problem / Choice / NeedOk (control_world) carry the rest. Windows' modules are
imported inside the calls, so this file loads anywhere.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from pathlib import Path

from .control_parts import Step
from .control_world import EXPLORER, Choice, Halted, NeedOk, Problem, Raw, Slow, Tab, Win, _own_title, browser, browsers, called, label

log = logging.getLogger("jarvis.control_world")

TABS_S = 0.4               # Brave's tabs get this long in one read
SKIP = {"desktop.ini", "thumbs.db"}              # Windows' own, never his
# What is drawn there is in no text, and their own text boxes say nothing of it.
DRAWS = frozenset("mspaint.exe paintdotnet.exe photoshop.exe illustrator.exe gimp.exe krita.exe inkscape.exe figma.exe blender.exe acad.exe".split())
SCAN_MAX = 20000           # files looked at in one folder
_com = threading.local()


# The older actions' own questions (tools.Confirm.kind) for what is easy to take back: a like, an
# ordinary setting, a saved sign-in, typing without sending, a task on his list. Every other kind,
# also one that isn't known, waits for "allowed".
AT_ONCE = frozenset("like settings signin type task".split())
_SEND = re.compile(r'^Send "(?P<text>.*)" to (?P<who>.+?)(?: on (?P<app>[^"]+?))?\??$', re.S)


def old_step(question: str) -> Step:
    """An older action's question as a step like the others: does it cost money or delete for good,
    what goes out, and to whom. Without a name in it, no "allowed" of an order can count for it."""
    from . import agent
    line, m = question.rstrip("? "), _SEND.match(question)
    text = m["text"] if m else ""
    kinds = agent.hard_kinds(line, ignore=text, screen=True)
    return Step("B", line, money="money" in kinds, for_good="delete" in kinds, targets=(m["who"],) if m else (),
                text=text, place=(m["app"],) if m and m["app"] else (), known=bool(m))


def _ready() -> None:
    """UI Automation and the sound calls need COM on this thread, once."""
    if getattr(_com, "on", False):
        return
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    _com.on = True


def side_of(rect: tuple, work: tuple) -> str:
    """Which part of its screen a window fills: "left", "right", "full" or "". Windows' own
    invisible borders make a snapped window some pixels wider than its half."""
    l, t, r, b = rect
    wl, wt, wr, wb = work
    w, h = wr - wl, wb - wt
    if w <= 0 or h <= 0:
        return ""
    near = max(24, w * 0.03)
    if b - t < h * 0.9:
        return ""
    at_left, at_right = abs(l - wl) <= near, abs(r - wr) <= near
    if at_left and at_right:
        return "full"
    if at_left and abs(r - (wl + w / 2)) <= near:
        return "left"
    if at_right and abs(l - (wl + w / 2)) <= near:
        return "right"
    return ""


def half(work: tuple, to: str, margin: tuple = (0, 0, 0, 0)) -> tuple:
    """(x, y, width, height) of the left / right half of a screen, with the window's
    invisible borders (left, top, right, bottom) added."""
    wl, wt, wr, wb = work
    mid = wl + (wr - wl) // 2
    l, r = (wl, mid) if to == "left" else (mid, wr)
    ml, mt, mr, mb = margin
    return l - ml, wt - mt, r - l + ml + mr, wb - wt + mt + mb


def size_text(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("bytes", "KB") or n >= 10 else f"{n:.1f} {unit}"
        n /= 1024
    return ""


SIGNED = frozenset(".exe .msi .msix .appx .dll .sys .cat .cab .ps1 .vbs .js .scr .com .msp".split())     # can carry a signature


def _trusted(path: str) -> bool:
    """Does Windows trust this file's signature (WinVerifyTrust, nothing shown, nothing asked of the web)?"""
    import ctypes
    from ctypes import wintypes as w

    class File(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("path", w.LPCWSTR), ("handle", w.HANDLE), ("subject", ctypes.c_void_p)]

    class Data(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("policy", ctypes.c_void_p), ("sip", ctypes.c_void_p), ("ui", w.DWORD),
                    ("revocation", w.DWORD), ("union", w.DWORD), ("file", ctypes.POINTER(File)), ("action", w.DWORD),
                    ("state", w.HANDLE), ("url", w.LPCWSTR), ("flags", w.DWORD), ("context", w.DWORD), ("settings", ctypes.c_void_p)]
    guid = (ctypes.c_byte * 16).from_buffer_copy(bytes.fromhex("6bc5aa0044cdd0118cc200c04fc295ee"))     # verify v2
    f = File(ctypes.sizeof(File), path, None, None)
    d = Data(ctypes.sizeof(Data), None, None, 2, 0, 1, ctypes.pointer(f), 0, None, None, 0x1000, 0, None)    # no window; the cache only
    call = ctypes.WinDLL("wintrust").WinVerifyTrust
    call.argtypes, call.restype = [w.HWND, ctypes.c_void_p, ctypes.c_void_p], w.LONG
    return call(None, ctypes.byref(guid), ctypes.byref(d)) == 0


def when_text(mtime: float, now: float) -> str:
    days = int(max(0.0, now - mtime) // 86400)
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago" \
        if days < 60 else time.strftime("%b %Y", time.localtime(mtime))


class PC:
    sync = False

    def __init__(self, app=None):
        self.app = app
        self._tools = getattr(app, "tools", None)

    @property
    def tools(self):
        if self._tools is None:
            raise Problem("Jarvis's own actions are not ready yet.")
        return self._tools

    @property
    def cfg(self) -> dict:
        return getattr(self._tools, "cfg", None) or getattr(self.app, "cfg", None) or {}

    @property
    def wc(self):
        from . import wincontrol
        return wincontrol.WORLD

    @property
    def ls(self):
        from . import livestate
        return livestate.WORLD

    def clock(self) -> float:
        return time.monotonic()

    def last_input(self) -> tuple[float, bool] | None:
        """(when a key, a button or the mouse was last used, on clock(), was it Jarvis's own?), None when nobody
        can tell."""
        import ctypes
        from ctypes import wintypes

        from . import inputwatch

        class LAST(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        try:
            li = LAST(ctypes.sizeof(LAST), 0)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
                return None
            age = ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
        except Exception:
            return None
        then = time.monotonic() - age
        return then, any(inputwatch.is_own(k, clock=lambda: then + 0.03) for k in ("key", "click"))

    def inside(self, x: Win | Tab, sure: bool = True) -> dict | None:
        """{"address", "texts"} of a window, or of a tab that shows, to tell later whether he did something in it.
        The texts are only fingerprints. "blind": a program with no text to read in it, a game or a drawing.
        None: it can't be read, or it is private. sure: that very tab must show."""
        from . import control_see as see, sites
        try:
            _ready()
            screen = see.Screen()
            w = screen.window(x.hwnd)
            if w is None or sure and isinstance(x, Tab) and (x.title or "") not in (w.title, sites.clean(w.title)) or see.why_private(w.exe, w.title):
                return None
            web = w.exe == browser() or w.exe in browsers()
            address = w.title if w.exe == EXPLORER else screen.address(x.hwnd) if web else ""
            if web and (not address or see.private_url(address)):
                return None
            address = re.sub(r"^(?:https?://)?(?:www\.)?|/$", "", address)
            got = screen.written(x.hwnd, empty=True)
            return {"address": address, "blind": not web and w.exe != EXPLORER and (not got or w.exe.lower() in DRAWS), "texts": tuple(
                hashlib.sha256(t.encode("utf-8", "replace")).hexdigest() for t in got if t)}
        except Exception as e:
            log.info("control world: what is in a window can't be read: %s", type(e).__name__)
            return None

    def downloading(self, since: float) -> bool:
        """Is a file on its way to Downloads that began after this moment on clock()? True when nobody can tell."""
        began = time.time() - (time.monotonic() - since) - 1
        try:
            from .control_hands import Desk
            with os.scandir(Desk.downloads_dir(self)) as it:
                return any(e.name.lower().endswith((".crdownload", ".part")) and e.stat().st_ctime >= began for e in it)
        except FileNotFoundError:
            return False
        except Exception as e:
            log.info("control world: Downloads can't be read: %s", type(e).__name__)
            return True

    def downloads(self) -> dict:
        """{name: (size, key)} of what is in Downloads (control_wait)."""
        from types import SimpleNamespace

        from .control_hands import Desk
        return Desk.downloads(SimpleNamespace(downloads_dir=lambda: Desk.downloads_dir(self)))

    def sleep(self, s: float) -> None:
        time.sleep(s)

    @staticmethod
    def stopped() -> bool:
        """World puts its own here: did he say "terminate" to the step on this thread?"""
        return False

    def _go_on(self) -> None:
        """After a wait or a search and between repeats, right before the next thing is done."""
        if self.stopped():
            raise Halted

    # ---- reading

    def events(self):
        """Windows' own word on what changes, for the live map (control_watch)."""
        from .control_watch import WinEvents
        return WinEvents()

    def front_key(self):
        hwnd = self.ls.foreground()
        return hwnd, next((t for h, _, t in self.ls.windows() if h == hwnd), "")

    def read(self) -> Raw:
        from . import livestate, sites
        snap = livestate.build(self.ls, deadline=time.monotonic() + TABS_S)
        works = self._works()
        wins = []
        for w in snap.windows:
            side = ""
            if not w.minimized:
                try:
                    side = side_of(self._rect(w.hwnd), works[w.screen])
                except Exception:
                    side = ""
            wins.append(Win(w.hwnd, w.pid, w.exe, w.app, w.title, w.screen, w.minimized, w.front,
                            side))
        if not any(w.front for w in wins):       # a dialog is no window of the list: its owner is
            up = self._owner(self.ls.foreground())
            for w in wins:
                w.front = w.hwnd == up
            wins.sort(key=lambda w: not w.front)
        tabs = [Tab(t.hwnd, t.title, t.site or "", sites.name(t.site) if t.site else "", t.playing,
                    t.showing, t.place, t.rid, t.name) for t in snap.tabs]
        age = None
        if snap.partial and snap.old_rows:       # an earlier read that ended too late: told, with its age
            age = snap.old_s
            tabs = self._tabs_of(snap.old_rows)
        # Brave is open, yet not one tab came: the strip wasn't readable, not an empty Brave.
        ok = not snap.partial and not (snap.brave_open and not tabs and
                                       any(w.exe == browser() for w in wins))
        return Raw(wins, tabs, ok, age)

    @staticmethod
    def _tabs_of(rows: list) -> list[Tab]:
        from . import sites
        return [Tab(r["hwnd"], r.get("title") or "", r.get("site") or "", sites.name(r["site"]) if r.get("site") else "",
                    bool(r.get("audible")), bool(r.get("showing")), int(r.get("place") or 0), r.get("rid"),
                    r.get("name") or "") for r in rows]

    def last_whole(self) -> tuple | None:
        """(begun at, tabs, Brave's titles then) of the newest tab read that ended, however long it took."""
        from . import livestate
        got = livestate._READER.whole(id(self.ls))
        if got is None:
            return None
        private = {r["hwnd"] for r in got[1] if livestate.PRIVATE_TAB.search(r.get("name") or "")}
        return got[0], self._tabs_of([r for r in got[1] if r["hwnd"] not in private]), got[2] or {}

    def ask_whole(self) -> None:
        """One tab read in the background, if the reader is idle."""
        from . import livestate, whichbrowser
        brave = [(h, t) for h, pid, t in self.ls.windows() if livestate._listed(self.ls, h, pid, t, -1) == (
            True, whichbrowser.exe())]
        livestate._READER.ask(lambda: self.ls.read_tabs([h for h, _ in brave]), id(self.ls), dict(brave))

    def try_cached(self) -> None:
        """At the start of control mode, in the background: one trial of the cached tab read (jarvis/tab_cached)."""
        from . import livestate, tab_cached, whichbrowser
        self.ls.fast = None
        if not (self.cfg.get("control_mode") or {}).get("cached_tabs"):
            return
        brave = {h: t for h, pid, t in self.ls.windows()
                 if livestate._listed(self.ls, h, pid, t, -1) == (True, whichbrowser.exe())}
        if brave:
            livestate._READER.ask(lambda: tab_cached.trial(self.ls, list(brave)), id(self.ls), brave)

    def read_info(self) -> tuple[float | None, bool]:
        """(seconds the last tab read took, did it come too late for its look?), for the log."""
        from . import livestate
        took = livestate._READER.took
        return took, took is not None and took > TABS_S

    def tab_state(self, t: Tab) -> tuple[str, str] | None:
        """That one tab's window read again now: ("showing" / "there" / "gone", its title). None: can't tell."""
        _ready()
        try:
            if not self.wc.is_window(t.hwnd):
                return "gone", ""
            fresh = list(self.ls.fresh_tabs(t.hwnd) or [])
            if t.rid is None or not fresh:
                return None
            for e in fresh:
                if self.ls.rid(e["tab"]) == t.rid:
                    return "showing" if e.get("showing") else "there", e.get("title") or ""
            return "gone", ""
        except Exception as e:
            log.info("control pc: one window's tabs couldn't be read (%s)", type(e).__name__)
            return None

    def _works(self) -> dict[int, tuple]:
        try:
            mons = (self.ls._mons or (0, None))[1]
            if mons is None:
                from . import control
                mons = control.monitors()
            return {m["number"]: m["work"] for m in mons}
        except Exception:
            return {}

    @staticmethod
    def _rect(hwnd: int) -> tuple:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def slow(self) -> Slow:
        _ready()
        s = Slow()
        try:
            from . import control
            s.screens = [{"number": m["number"], "name": m["name"]} for m in control.monitors()]
        except Exception:
            log.info("control world: the screens weren't read", exc_info=True)
        try:
            from .media import shared
            ss = shared().sessions()
            s.playing = [x.label() for x in ss if x.playing]
            s.paused = [x.label() for x in ss if x.status == "Paused"]
        except Exception:
            log.info("control world: what plays wasn't read", exc_info=True)
        try:
            from .tools import system_volume
            s.volume = round(system_volume() * 100)
            s.muted = self._muted()
        except Exception:
            log.info("control world: the volume wasn't read", exc_info=True)
        return s

    @staticmethod
    def _endpoint():
        _ready()
        from pycaw.pycaw import AudioUtilities
        return AudioUtilities.GetSpeakers().EndpointVolume

    def _muted(self) -> bool:
        return bool(self._endpoint().GetMute())

    def timers(self) -> list[str]:
        from . import timers
        now = timers.now_dt().timestamp()
        out = []
        for t in timers.active():
            what = f"reminder to {t['text']}" if t["kind"] == "reminder" else \
                f"{t['name']} timer" if t["name"] else f"{timers.dur_text(t['seconds'])} timer"
            left = max(1, round((t["end"] - now) / 60))
            out.append(f"{what}, {timers.dur_text(left * 60)} left")
        return out

    def timer_ids(self) -> list[str]:
        from . import timers
        return [t["id"] for t in timers.active()]

    def now(self):
        from . import timers
        return timers.now_dt()

    def timer_records(self) -> list[dict]:
        """Each one whole, so that it can be put back, and with what it is called in a line."""
        from . import timers
        return [{**t, "left": max(1.0, t["end"] - timers._clock()), "label": f"the reminder to {t['text']}" if t["kind"] == "reminder" else "study mode" if t["kind"] == "study" else
                 f"the {t['name'] or timers.dur_text(t['seconds'])} timer"} for t in timers.active()]

    # ---- windows and tabs

    def refusal(self, w: Win) -> str:
        from . import wincontrol
        return wincontrol._refusal(w.hwnd, w.pid, w.exe, w.title, self.wc) or ""

    def _alive(self, w: Win) -> bool:
        return self.wc.is_window(w.hwnd) and self.wc.pid_of(w.hwnd) == w.pid

    def _hit(self, t: Tab) -> dict:
        """That very tab, read now in this thread (livestate's matching by runtime id)."""
        from . import livestate
        _ready()
        snap = livestate.Snapshot(id="control", at=livestate.now(), tabs=[livestate.Tab(
            id="t1", title=t.title, site=t.site or None, playing=t.playing, showing=t.showing,
            window=None, hwnd=t.hwnd, place=t.place, rid=t.rid, name=t.name)])
        hit, why = livestate._resolve_tab(snap, "t1", self.ls)
        if hit is None:
            raise Problem(why)
        return hit

    def was_in(self, t: Tab) -> None:
        from . import browser
        browser.used_tab(t.hwnd, t.rid)

    def address(self, t: Tab) -> str:
        """The address of a tab that shows; "" when it can't be read."""
        from . import browser
        try:
            return browser.active_url(self._hit(t)["win"], wait=0.2)
        except Problem:
            return ""

    def send_tab(self, t: Tab, url: str) -> bool:
        from . import browser
        hit = self._hit(t)
        return browser.navigate_tab(hit["win"], hit["tab"], url, t.site or None)

    def close_quiet(self, t: Tab) -> bool:
        """Its own small x, pressed without the mouse and without bringing Brave up. False: it has none now."""
        try:
            hit = self._hit(t)
            for c in hit["tab"].GetChildren():
                if c.ControlTypeName == "ButtonControl" and re.match(r"close\b", c.Name or "", re.I):
                    c.GetInvokePattern().Invoke()
                    log.info("control pc: a tab was closed by its own x")
                    return True
            log.info("control pc: a tab has no x of its own to press")
        except Exception as e:
            log.info("control pc: a tab couldn't be closed quietly (%s)", type(e).__name__)
        return False

    def show_tab(self, t: Tab) -> str:
        from . import livestate
        return livestate._show(self._hit(t), self.wc) or ""

    def bring(self, w: Win) -> str:
        if not self._alive(w):
            return f"{w.app} isn't open any more."
        # While its dialog is up the window itself can't come to the front: the dialog can.
        return "" if self.ls.bring_up(self._dialog(w.hwnd) or w.hwnd) else \
            f"Windows kept {w.app} behind."

    def close_window(self, w: Win) -> str:
        """The normal close (WM_CLOSE): an app with unsaved work asks him itself."""
        if not self._alive(w):
            return ""
        return "" if self.wc.post_close(w.hwnd) else f"Windows didn't let me close {w.app}."

    def asking(self, w: Win) -> bool:
        """Is a dialog of its own open over this window, so that it can't be used ("Do you want to
        save your changes?")?"""
        return bool(self._dialog(w.hwnd))

    def unsaved(self, w: Win) -> bool | None:
        """Does this window hold work that isn't saved? By the mark in its title, or by what Office says of that very
        document; None: it is a document and nobody can tell. Asked only for a question he is asked anyway."""
        title = re.sub(r" - (?:Word|Excel|PowerPoint)\W*$", "", w.title or "").strip()
        if re.match(r"[*\u25cf]", title) or title.endswith("*"):
            return True
        kind = {"winword.exe": ("Word.Application", "Documents"), "excel.exe": ("Excel.Application", "Workbooks"),
                "powerpnt.exe": ("PowerPoint.Application", "Presentations")}.get(w.exe)
        if kind is None:
            return False
        try:
            import comtypes.client
            _ready()
            docs = getattr(comtypes.client.GetActiveObject(kind[0], dynamic=True), kind[1])
            hit = [d for d in (docs(i) for i in range(1, min(int(docs.Count), 50) + 1))
                   if title.lower().startswith(re.sub(r"\.\w{3,4}$", "", str(d.Name)).lower())]
            return not all(bool(d.Saved) for d in hit) if hit else None
        except Exception:
            log.info("control world: couldn't tell whether a document is saved")
            return None

    @staticmethod
    def _owner(hwnd: int) -> int:
        """The window a dialog belongs to in the end; the window itself when it has no owner."""
        import ctypes
        try:
            u = ctypes.WinDLL("user32")
            u.GetAncestor.argtypes, u.GetAncestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
            return int(u.GetAncestor(hwnd, 3) or 0) if hwnd else 0           # GA_ROOTOWNER
        except Exception:
            log.debug("couldn't see whose dialog is in front", exc_info=True)
            return 0

    @staticmethod
    def _dialog(hwnd: int) -> int:
        """The dialog that keeps this window from being used now, or 0."""
        import ctypes
        from ctypes import wintypes
        try:
            u = ctypes.WinDLL("user32")          # our own handle: its types are nobody else's
            u.GetLastActivePopup.argtypes, u.GetLastActivePopup.restype = [wintypes.HWND], wintypes.HWND
            u.IsWindowEnabled.argtypes = u.IsWindowVisible.argtypes = [wintypes.HWND]
            top = u.GetLastActivePopup(hwnd)
            return int(top) if top and top != hwnd and u.IsWindowVisible(top) and \
                not u.IsWindowEnabled(hwnd) else 0
        except Exception:
            log.debug("couldn't see whether a window has a dialog open", exc_info=True)
            return 0

    def close_tab(self, t: Tab) -> tuple[str, str]:
        from . import browser, livestate, wincontrol
        hit = self._hit(t)
        url = ""
        try:                                     # its address, so it can come back later
            if not livestate._show(hit, self.wc) and \
                    self.wc.showing_title(hit["win"]) == (hit.get("title") or ""):
                url = browser.active_url(hit["win"], wait=0.3)
        except Exception:
            log.debug("couldn't read the tab's address", exc_info=True)
        self._go_on()
        said = wincontrol._close_tab_now(hit, self.wc)
        return ("" if said.startswith("Closed") else said), url

    def reopen(self, x, url: str, newest: bool) -> str:
        from . import livestate
        if isinstance(x, Tab):
            address = livestate.clean_url(url) if url else ""
            if address:
                self.tools._browse_how(address)
                return ""
            if not newest:
                raise Problem(f"I don't know the address of the {label(x)}, and {called()} only gives back "
                              "the last tab that was closed.")
            return self._undo_close(x.hwnd)
        if x.exe == browser():
            return self._undo_close(0)
        name = _own_title(x)
        if x.exe == EXPLORER:
            return self.launch("folder", name, False)
        if re.search(r"\.\w{2,5}$", name):
            hits = [h for h in self.find(name, "", "file", "best")
                    if Path(h["path"]).name.lower() == name.lower().lstrip("*")]
            self._go_on()
            if hits:
                self.launch("file", hits[0]["path"], False)
                return ""
            self.launch("app", x.app, True)
            return f"Only the app: I couldn't find the file {name}."
        self.launch("app", x.app, True)
        return ""

    def _undo_close(self, hwnd: int) -> str:
        """Brave's own "reopen closed tab" (Ctrl+Shift+T), in the window it was in."""
        wins = [w for w in self.read().windows if w.exe == browser()]
        if not wins:
            self.launch("app", called().lower(), False)
            end = self.clock() + 6
            while not wins and self.clock() < end:
                self._go_on()
                self.sleep(0.3)
                wins = [w for w in self.read().windows if w.exe == browser()]
            if not wins:
                raise Problem(f"{called()} didn't open.")
            self.sleep(1.0)
        self._go_on()
        w = next((w for w in wins if w.hwnd == hwnd), wins[0])
        why = self.bring(w)
        if why or self.wc.foreground() != w.hwnd:
            raise Problem(why or f"{called()} isn't in front, so I didn't press anything.")
        self._go_on()
        try:
            self.wc.press(w.hwnd, ["ctrl", "shift"], "t", 1)
        except RuntimeError as e:
            raise Problem(str(e) or "I stopped.") from None
        return ""

    # ---- where windows are

    def placement(self, w: Win):
        import ctypes
        u = ctypes.windll.user32
        return self._rect(w.hwnd), bool(u.IsZoomed(w.hwnd)), bool(u.IsIconic(w.hwnd))

    def put_back(self, w: Win, p) -> None:
        import ctypes
        if not self._alive(w):
            return
        u = ctypes.windll.user32
        (l, t, r, b), zoomed, small = p
        if small:
            u.ShowWindow(w.hwnd, 7)              # minimised, without taking the keyboard
            return
        u.ShowWindow(w.hwnd, 9)
        u.SetWindowPos(w.hwnd, None, l, t, r - l, b - t, 0x0004 | 0x0010)
        if zoomed:
            u.ShowWindow(w.hwnd, 3)

    @staticmethod
    def _margin(hwnd: int, rect: tuple) -> tuple:
        """A window's invisible borders: what Windows says it covers, less what is drawn."""
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        try:
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r),
                                                          ctypes.sizeof(r)) or r.right <= r.left:
                return 0, 0, 0, 0
        except Exception:
            return 0, 0, 0, 0
        got = r.left - rect[0], r.top - rect[1], rect[2] - r.right, rect[3] - r.bottom
        return got if all(0 <= m <= 40 for m in got) else (0, 0, 0, 0)

    def place(self, w: Win, to: str, screen: int | None) -> str:
        import ctypes
        from . import control, livestate, timing
        if not self._alive(w):
            return f"{w.app} isn't open any more."
        try:
            if self.wc.class_name(w.hwnd) in livestate.SHELL_CLASSES:
                return "That's the desktop or the taskbar, not a window."
        except Exception:
            pass
        u = ctypes.windll.user32
        if to == "screen" or (to == "full" and screen):
            why = control.move_to_monitor(w.hwnd, int(screen))
            if why or to == "screen":
                return why or ""
        if to in ("left", "right"):
            works = self._works()
            work = works.get(screen or w.screen or 1)
            if not work:
                return "I couldn't read the screens."
            timing.effect()
            if u.IsIconic(w.hwnd) or u.IsZoomed(w.hwnd):
                u.ShowWindow(w.hwnd, 9)
                self.sleep(0.1)
            x, y, cx, cy = half(work, to, self._margin(w.hwnd, self._rect(w.hwnd)))
            u.SetWindowPos(w.hwnd, None, x, y, cx, cy, 0x0004)       # NOZORDER
            self.ls.bring_up(w.hwnd)
            return ""
        timing.effect()
        u.ShowWindow(w.hwnd, {"minimise": 6, "full": 3, "restore": 9}[to])
        if to != "minimise":
            self.ls.bring_up(w.hwnd)
        return ""

    # ---- through tools.Tools

    def _go(self, make):
        """Run one of today's actions; World looks afterwards whether it worked."""
        from .tools import ToolError
        _ready()
        try:
            plan = make()
            if plan.ask:
                raise Choice(plan.ask)
            if plan.prefetch:
                plan.prefetch()
            self._go_on()
            out = plan.run()
        except ToolError as e:
            raise Problem(str(e)) from None
        self.plan = plan
        return self._came_of(out)

    def _came_of(self, out) -> str:
        """What an older action gave back. Its "allowed, allowed" question is one of two kinds
        (full_access.md 1): what is easy to take back is done at once, the rest waits as a step
        that says what it is and whom it is for."""
        from .tools import Confirm, Failed, Question
        for _ in range(3):
            if not (isinstance(out, Confirm) and out.kind in AT_ONCE):
                break
            self._go_on()
            out = out.resume()
        if isinstance(out, Question):
            raise Choice(out.text)
        if isinstance(out, Confirm):
            c = out
            raise NeedOk(c.question, lambda: self._came_of(c.resume()), old_step(c.question))
        if isinstance(out, Failed):
            raise Problem(str(out))
        return out if isinstance(out, str) else ""

    def is_folder(self, path: str) -> bool:
        return os.path.isdir(path)

    def fits(self, kind: str, name: str, x) -> bool:
        """The same names Jarvis opens things by ("browser" is Brave, "my mail" is Gmail)."""
        from . import sites, wincontrol
        from .tools import web_app, windows_folder
        if isinstance(x, Tab):
            if kind == "address":
                return bool(x.site) and sites.of_url(name) == x.site
            hit = web_app(name, self.cfg)
            return bool(hit and x.site and sites.of_url(hit[1]) == x.site)
        if kind == "folder":
            path = windows_folder(name) or name
            return x.exe == EXPLORER and wincontrol._squash(wincontrol._folder_title(x.title)) == \
                wincontrol._squash(os.path.basename(path.rstrip("\\/")) or path)
        if kind != "app":
            return False
        word = wincontrol.APP_WORDS.get(" ".join(name.lower().split()), name)
        return any(w[0] == x.hwnd for w in wincontrol.find_apps(word, self.wc))

    def launch(self, kind: str, name: str, new: bool) -> str:
        """Start it; "page" when it opens as a page in Brave."""
        from . import livestate, sites
        from .tools import CHAT_WEB, is_claude, web_address, web_app
        if kind == "address":
            url = livestate.clean_url(name)
            if not url:
                raise Problem("That isn't an address I can open.")
            self.tools._browse_how(url)
            return "page"
        if kind == "folder":
            if os.path.isdir(name):
                self._go(lambda: self.tools._open_file_plan(name))
            else:
                self._go(lambda: self.tools._open_place(name, "folder"))
            return ""
        if kind == "file":
            if not os.path.exists(name):         # what kind it is, World has checked
                raise Problem(f"{os.path.basename(name)} is not there any more.")
            self._go(lambda: self.tools._open_file_plan(name))
            return "page" if name.lower().endswith((".pdf", ".html", ".htm", ".svg")) else ""
        site = web_app(name, self.cfg)
        if kind == "site" and site is None:
            from . import control_ask
            ai = control_ask.which(name)
            address = control_ask.NEW[ai] if ai else web_address(name)
            if not address:
                raise Problem(f"I don't know the address of {name}: search for it instead.")
            url = f"https://{address.removeprefix('https://')}"
            # A site he has open is that tab, the one he was in last; a page inside a site is opened.
            home = ai or not re.search(r"[^/]/[^/]", address) and sites.of_url(url)
            self.tools._browse_how(url, site=None if new or not home else home)
            return "page"
        if site is None and new:
            app = self.tools.find_app(name)
            if app is not None and called().lower() not in app["Name"].lower():
                self._start(app["AppID"])
                return ""
        if site is None and is_claude(name) and self.tools.claude_tab():      # a page then, no window to wait for
            self._go(lambda: self.tools._open_app(name))
            return "page"
        self._go(lambda: self.tools._open_app(f"{name} in a new tab" if site and new else name))
        return "page" if site and site[0] not in CHAT_WEB else ""

    @staticmethod
    def _start(app_id: str) -> None:
        """Another window of an app (the plain "open" brings the open one up instead)."""
        import subprocess
        from . import timing
        timing.effect()
        if re.match(r"^[a-zA-Z]:\\", app_id):
            os.startfile(app_id)
        else:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])

    def search(self, query: str, site: str) -> str:
        from . import defaults
        from .tools import site_search
        self._go(lambda: self.tools._web_search(query, site or None))
        hit = site_search(site, query) if site else None
        return hit[0] if hit else str(defaults.get("search", self.cfg) or "google").title()

    def play(self, query: str, where: str, newest: bool) -> str:
        if where == "spotify":
            return self._go(lambda: self.tools._spotify_play(query))
        if where == "netflix":
            return self._go(lambda: self.tools._netflix_open(query))
        return self._go(lambda: self.tools._video(query, newest))

    def play_tab(self, t: Tab) -> None:
        hit = self._hit(t)
        if t.site in ("youtube", "netflix"):
            self.wc.play(t.site, hit["win"], hit["tab"])
        elif not t.playing:
            self._go(lambda: self.tools._media("play", t.site_name))

    def media(self, do: str, what: str, seconds) -> str:
        if do in ("play", "pause", "next", "previous"):
            return self._go(lambda: self.tools._media(do, what or None))
        from . import control
        _ready()
        app = self._player(what)
        try:
            app = control.pick_app(app, do)
            return control.app_control(app, do, int(seconds) if seconds else None, None) or ""
        except (RuntimeError, control.BadKeys) as e:
            return str(e) or "That didn't work."

    @staticmethod
    def _player(what: str) -> str:
        """The name control's keys go by, for the player he named or the one that plays."""
        low = what.lower()
        for word, app in (("netflix", "netflix"), ("prime", "prime"), ("hotstar", "hotstar"),
                          ("spotify", "spotify"), ("vlc", "video player"), ("youtube", "youtube"),
                          ("player", "video player"), ("brave", "brave"), (called().lower(), "brave")):
            if word in low:
                return app
        try:
            from .media import shared
            x = next((s for s in shared().sessions() if s.playing), None)
        except Exception:
            x = None
        if x is not None and x.browser:
            return {"netflix": "netflix", "prime video": "prime", "hotstar": "hotstar"}.get(
                x.site or "", "youtube")
        if x is not None:
            return "spotify" if "spotify" in x.app.lower() else "video player"
        return "youtube"

    def volume(self, level, by, app: str):
        """(before, after), 0 to 100."""
        from .tools import system_volume, volume_app
        _ready()
        exes, shown = volume_app(app)
        if app and not exes:
            app = ""                             # "the PC", "the laptop"
        if not app:
            before = round(system_volume() * 100)
            system_volume(max(0, min(100, level if level is not None else before + by)) / 100)
            return before, round(system_volume() * 100)
        steps = 1 if level is not None else max(1, round(abs(by) / 10))
        was = now = None
        for _ in range(steps):
            if self.stopped() and now is not None:
                break
            said = self._go(lambda: self.tools._volume(
                "set" if level is not None else "up" if by > 0 else "down", level, app))
            m = re.search(r"(\d+)% \(was (\d+)%\)", self.plan.label or "")
            if said or not m:
                raise Problem(said or f"I couldn't set {shown}'s volume.")
            now = int(m[1])
            was = int(m[2]) if was is None else was
        return was, now

    def mute(self, on: bool) -> None:
        from . import timing
        timing.effect()
        self._endpoint().SetMute(1 if on else 0, None)

    # ---- files

    def _folder(self, name: str) -> str:
        """The folder he means, as a path."""
        from .files import NoDrive, direct_place
        from .tools import windows_folder
        if os.path.isdir(name):
            return name
        path = self.tools.memory.place(name)
        if path and os.path.isdir(path):
            return path
        try:
            path = windows_folder(name) or direct_place(name)
        except NoDrive as e:
            raise Problem(str(e)) from None
        if path is None:
            hits = self.tools.files.search(name, "folder")
            path = hits[0].path if hits and hits[0].score >= 0.5 else None
        if path is None:
            raise Problem(f'I couldn\'t find a folder called "{name}".')
        return path

    def find(self, name: str, folder: str, kind: str, pick: str, now: float | None = None) -> list[dict]:
        """[{"path", "folder", "score", "size_text", "when"}], best first. With a folder it
        looks at what is really in it now; else in the index of his drives."""
        from .files import AUDIO, DOCS, NOISY, VIDEO
        from .wincontrol import WORD_OK, name_score
        now = time.time() if now is None else now
        exts = {"document": DOCS, "video": VIDEO, "audio": AUDIO}.get(kind)
        out = []

        def fits(path: str, is_dir: bool) -> bool:
            ext = os.path.splitext(path)[1].lower()
            return is_dir == (kind == "folder") if kind in ("file", "folder") else \
                exts is None or (not is_dir and ext in exts)
        if folder:
            try:
                with os.scandir(self._folder(folder)) as it:
                    for n, e in enumerate(it):
                        if n >= SCAN_MAX:
                            break
                        try:
                            is_dir = e.is_dir()
                            st = e.stat()
                        except OSError:
                            continue
                        if e.name.startswith((".", "~$")) or e.name.lower() in SKIP or not fits(e.path, is_dir):
                            continue
                        score = max(name_score(name, os.path.splitext(e.name)[0]), name_score(name, e.name)) if name else 1.0
                        if score < WORD_OK:
                            continue
                        out.append({"path": e.path, "folder": is_dir, "score": score,
                                    "size": 0 if is_dir else st.st_size, "mtime": st.st_mtime})
            except OSError as e:
                raise Problem(f"I couldn't read that folder ({e.strerror or 'not allowed'}).") from None
        else:
            hits = self.tools.files.search(name, "folder" if kind == "folder" else
                                           "file" if kind != "any" else "any",
                                           limit=200 if pick != "best" else 30)
            for h in hits:
                if h.score < 0.5 or not fits(h.path, h.is_dir) or \
                        pick != "best" and (not h.full or NOISY.search(h.path)):
                    continue
                try:
                    st = os.stat(h.path)
                except OSError:                  # gone since the index was made
                    continue
                out.append({"path": h.path, "folder": h.is_dir, "score": round(h.score, 3),
                            "size": 0 if h.is_dir else st.st_size, "mtime": st.st_mtime})
        if pick == "biggest":
            out = [h for h in out if not h["folder"]]
            if kind != "folder" and name:        # the index knows only documents, videos and music
                have = {os.path.normcase(h["path"]) for h in out}
                for where in ("downloads", "desktop"):
                    try:
                        out += [h for h in self.find(name, where, kind, pick, now) if os.path.normcase(h["path"]) not in have]
                    except Problem:
                        continue
        out.sort(key={"newest": lambda h: -h["mtime"], "biggest": lambda h: -h["size"]}.get(
            pick, lambda h: -h["score"]))
        for h in out:
            h["size_text"] = "" if h["folder"] else size_text(h["size"])
            h["when"] = when_text(h["mtime"], now)
        return out[:20]

    def has(self, kind: str, name: str) -> bool:
        """Is there one with this very name? Never a likeness: "zorblat" is no program because one sounds like it."""
        from .tools import web_app, windows_folder
        words = re.findall(r"\w+", name.lower())
        if kind == "site":
            return web_app(name, self.cfg) is not None
        if kind == "app":
            app = self.tools.find_app(name)
            return web_app(name, self.cfg) is not None or app is not None and bool(words) and \
                set(words) <= set(re.findall(r"\w+", app["Name"].lower())) | {"app", "the", "my", "microsoft", "ms"}
        if os.path.isabs(name):
            return os.path.exists(name)
        if kind == "folder" and (windows_folder(name) or self.tools.memory.place(name)):
            return True
        stem = lambda s: re.findall(r"\w+", os.path.splitext(s)[0].lower())
        return any(h.is_dir == (kind == "folder") and stem(os.path.basename(h.path)) == stem(name)
                   for h in self.tools.files.search(name, kind, limit=5))

    def stamp(self, path: str) -> tuple | None:
        """What the disk says of this file: another one in its place has another. None: it isn't there."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        return st.st_size, st.st_mtime_ns

    def publisher(self, path: str) -> str:
        """"Windows doesn't know who made it" for a program whose signature is missing or not trusted; "" when it is
        good, or when nobody can tell."""
        if os.path.splitext(path)[1].lower() not in SIGNED or os.name != "nt":
            return ""
        try:
            if os.path.getsize(path) > 400 * 1024 * 1024:       # its whole content is read for it: too slow
                return ""
            return "" if _trusted(path) else "Windows doesn't know its publisher"
        except Exception:
            log.debug("control world: no answer about a signature", exc_info=True)
            return ""

    # ---- timers and notes

    def timer(self, do: str, seconds: int, name: str, text: str, at: str, every: bool) -> str:
        from . import timers
        args = {"op": do, "name": name, "text": text, "at": at, "all": every}
        if seconds:
            args["seconds"] = seconds
        return self._go(lambda: timers.plan("timer", args))

    def timer_drop(self, tid: str) -> bool:
        from . import timers
        return bool(timers.cancel_id(tid))

    def timer_put_back(self, records: list[dict]) -> None:
        from . import timers
        timers.put_back(records)

    def remind_on(self, when, text: str) -> str:
        """A reminder for another day."""
        from . import control_timer, timers
        try:
            timers.add(when.timestamp() - timers.now_dt().timestamp(), kind="reminder", text=text, most_days=control_timer.MOST_DAYS + 1)
        except ValueError as e:
            raise Problem(str(e)) from None
        return f"Reminder set: {text}, {control_timer.when_text(when, timers.now_dt().date())}."

    def note(self, text: str) -> str:
        from . import secondbrain
        from .memory import NOT_KEPT, keeps_out
        if keeps_out(text):
            raise Problem(NOT_KEPT)
        said = self._go(lambda: self.tools._second_brain_control("note", text))
        if said == secondbrain.NOT_ON or not said.startswith("Noted"):
            raise Problem("Second Brain, where his notes go, isn't on. A new Notepad window can "
                          "take the note instead.")
        return said
