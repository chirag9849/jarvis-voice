"""A made-up PC for the tests of control mode's conversation (part B; every part uses it).

    world, see, hands, pc = fake_world.make(SCENE_WORLD)

- `pc`     FakePC: the PC itself, plain data: pc.windows, pc.tabs, pc.playing, pc.volume,
           pc.timers_list, pc.typed, pc.clicked, pc.searched, pc.files, and pc.log (every
           thing that was really done, in order).
- `world`  the REAL control_world.World working on that PC: its rules are what is tested.
- `see`    FakeSee: control_see's tools over pc.pages and pc.elements (control_parts.Part).
- `hands`  FakeHands: control_hands' tools on the same (control_parts.Part).

The world format (talk_format.json "world"): windows {id, exe, title, front, saved}, tabs {id,
win, pos, site, title, showing}, pages {tab or window id: visible text}, elements {tab id:
[{id, label}]}, files [names], playing {where, title}, volume. Missing parts are empty. Extra
keys it also takes: windows screen / minimized / side, tabs playing, screens [{number, name}],
apps [names that can be started], sites {name: site key}, files as {"path", "size", "days"}.

AI chats (a page of Claude, ChatGPT or Gemini, or the Claude app's window): Enter or Send puts what
stands in the message box in the chat, and the next of "replies" {place: [texts]} appears under it.
"chats" {tab or window id: {name: text}}: several chats in one page or window; the one that its title
names (else the first) is open, and a click on an element with the name of another opens that one, with
its own draft. A "place" is an id, or "id/chat name" where there are several. The same "chats" on any
other site are its pages (or the documents of a project): the menu stays, a click changes the text.
"more" {id: {"to": "up" or "down", "parts": [text or {"text", "elements"}]}}: a long chat or list that
loads one part more with each scroll that way. pc.later [{"at": made-up time, "in": place, "text"}]: words that
appear on a page once pc.t is there. pc.looked: (place, parts loaded) of every page text that was read.

Switches for edge cases: pc.no_rids (Brave gives no runtime ids), pc.tabs_fail (the tabs can't
be read), pc.deaf (names whose opening never shows a window), pc.stuck (ids that won't move or
come up), pc.he(...) his own hand: pc.he("front", "w2"), ("tab", "t3"), ("close", "w1").
Nothing here can reach a real window: no Windows module is imported.
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from datetime import datetime

from jarvis import control_fetch, control_timer, control_wait, control_world as cw
from jarvis.control_parts import Done, Marks

APPS = {"calculator": "CalculatorApp.exe", "paint": "mspaint.exe", "notepad": "notepad.exe",
        "word": "WINWORD.EXE", "excel": "EXCEL.EXE", "powerpoint": "POWERPNT.EXE",
        "spotify": "Spotify.exe", "vlc": "vlc.exe", "file explorer": "explorer.exe",
        "settings": "SystemSettings.exe", "whatsapp": "WhatsApp.exe", "telegram": "Telegram.exe",
        "discord": "Discord.exe", "steam": "steam.exe", "brave": "brave.exe", "photos":
        "Photos.exe", "task manager": "Taskmgr.exe", "camera": "WindowsCamera.exe", "claude":
        "claude.exe", "outlook": "OUTLOOK.EXE", "teams": "ms-teams.exe", "zoom": "Zoom.exe",
        "sticky notes": "Microsoft.Notes.exe", "clock": "Time.exe"}
SITES = {"youtube": "YouTube", "netflix": "Netflix", "gmail": "Gmail", "amazon": "Amazon",
         "flipkart": "Flipkart", "google": "Google", "chatgpt": "ChatGPT", "prime video":
         "Prime Video", "hotstar": "JioHotstar", "whatsapp": "WhatsApp", "linkedin": "LinkedIn",
         "reddit": "Reddit", "github": "GitHub", "maps": "Google Maps", "wikipedia": "Wikipedia",
         "instagram": "Instagram", "calendar": "Google Calendar", "drive": "Google Drive",
         "docs": "Google Docs", "sheets": "Google Sheets", "x": "X", "myntra": "Myntra",
         "zomato": "Zomato", "swiggy": "Swiggy"}
GOOGLE = {"mail google": "gmail", "docs google": "docs", "maps google": "maps", "drive google": "drive",
          "calendar google": "calendar", "web whatsapp": "whatsapp"}
HOSTS = {"gmail": "mail.google.com", "whatsapp": "web.whatsapp.com",      # where a page is private
         "claude": "claude.ai", "claude ai": "claude.ai", "gemini": "gemini.google.com"}     # ... and the AI chats
FOLDERS = ("downloads", "documents", "desktop", "pictures", "music", "videos")


def _key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _site(value: str) -> tuple[str, str]:
    """(key, name) of a scene's site: "youtube", "YouTube", "youtube.com"."""
    from jarvis import control_ask
    if ai := next((n for n, u in control_ask.NEW.items() if value == u), "") or control_ask.which(value):
        return ai, control_ask.NAMES[ai]
    k = _key(re.sub(r"^(?:https?://)?(?:www\.)?|\.(?:com|in|org|net|co\.in)\b.*$", "",
                    str(value or "").lower()))
    if not k:
        return "", ""
    k = GOOGLE.get(k, k)
    for key, name in SITES.items():
        if k in (key, _key(name)):
            return key, name
    return k, str(value).split(".")[0].title() if "." in str(value) else str(value)


class FakePC:
    """The PC as plain data, with control_world.PC's methods."""

    sync = True                    # World reads it directly, with no threads

    def __init__(self, world: dict | None = None):
        d = world or {}
        self.t = 1000.0
        self.used = (0.0, False)                 # his last key or click, on the clock; was it Jarvis's own?
        self.holds, self.loading = {}, False     # what stands in a page or window (inside); a download runs
        self.lock = threading.RLock()
        self.log: list[tuple] = []
        self.no_rids = self.tabs_fail = False
        self.deaf: set[str] = set()
        self.stuck: set[str] = set()
        self.brain_on = True               # Second Brain takes notes
        self._n = 100
        self.windows: list[cw.Win] = []
        self.saved: dict[int, bool] = {}
        self.dialogs: set[int] = set()       # windows that ask "Do you want to save?" now
        self.lost: dict[int, list] = {}    # the tabs of a closed Brave window
        self.tabs: list[cw.Tab] = []
        for w in d.get("windows") or []:
            exe = str(w.get("exe") or "")
            exe = exe if exe.lower().endswith(".exe") else exe + ".exe"
            self._n += 1
            win = cw.Win(self._n, self._n + 5000, exe.lower(), w.get("app") or self._app(exe),
                         str(w.get("title") or ""), w.get("screen") or 1, bool(w.get("minimized")),
                         bool(w.get("front")), w.get("side") or "", id=str(w["id"]))
            self.windows.append(win)
            self.saved[win.hwnd] = bool(w.get("saved", True))
        self.windows.sort(key=lambda w: not w.front)
        by_id = {w.id: w for w in self.windows}
        for t in sorted(d.get("tabs") or [], key=lambda t: (str(t.get("win")), t.get("pos") or 0)):
            win = by_id[str(t["win"])] if t.get("win") else next(
                w for w in self.windows if w.exe == cw.browser())
            self._add_tab(win, str(t.get("site") or ""), str(t.get("title") or ""),
                          bool(t.get("showing")), str(t["id"]), bool(t.get("playing")))
        self.pages: dict[str, str] = dict(d.get("pages") or {})
        self.elements: dict[str, list[dict]] = {k: [dict(e) for e in v] for k, v in
                                                (d.get("elements") or {}).items()}
        self.files = [{"path": f, "size": 0, "days": i} if isinstance(f, str) else
                      {"size": 0, "days": 0, **f, "path": f.get("path") or f.get("name")}
                      for i, f in enumerate(d.get("files") or [])]
        p = d.get("playing") or {}
        self.playing: dict | None = {"where": p.get("where") or "", "title": p.get("title") or ""} \
            if p else None
        self.paused: dict | None = None
        self.level = int(d.get("volume") if d.get("volume") is not None else 50)
        self.app_levels: dict[str, int] = {}
        self.muted = False
        self.timers_list: list[dict] = [dict(t, id=f"x{i}") for i, t in
                                        enumerate(d.get("timers") or [])]
        self.screens = d.get("screens") or [{"number": 1, "name": "left"},
                                            {"number": 2, "name": "right, main"}]
        self.apps = {**APPS, **{_key(a): _key(a).replace(" ", "") + ".exe" for a in
                                d.get("apps") or []}}
        self.notes: list[str] = []
        self.typed: list[dict] = []        # {"in": id, "text": ...}
        self.boxes: dict[str, str] = {}    # what stands now in a box or where he writes on a page
        self.sent: dict[str, list[str]] = {}   # place -> the messages that went out in it
        self.replies: dict[str, list[str]] = {k: list(v) for k, v in (d.get("replies") or {}).items()}
        self.chats: dict[str, dict[str, str]] = {k: dict(v) for k, v in (d.get("chats") or {}).items()}
        self.chat_open: dict[str, str] = {}    # the chat that shows, where there are several
        self.drafts: dict[str, dict] = {}      # place -> what stood in its boxes when he left it
        for at, all_ in self.chats.items():
            title = str(getattr(self.by_id(at), "title", ""))
            self.chat_open[at] = next((n for n in all_ if n.lower() in title.lower()), next(iter(all_)))
            self.pages[at] = all_[self.chat_open[at]]
        self.more: dict[str, dict] = {k: {"to": v.get("to") or "down", "parts": list(v["parts"])} for k, v in (d.get("more") or {}).items()}
        self.loaded: dict[str, int] = {}       # id -> how many parts of "more" are there
        self.later: list[dict] = []
        self.looked: list[tuple] = []
        self.clicked: list[str] = []
        self.keys: list[str] = []
        self.scrolled: list[tuple] = []
        self.searched: list[dict] = []     # {"site", "query"}
        self.ids = None                    # World's _Ids, so new things keep their real ids

    @staticmethod
    def _app(exe: str) -> str:
        from jarvis import wincontrol
        low = exe.lower()
        for name, e in APPS.items():
            if e.lower() == low:
                return wincontrol.NAMES.get(low) or name.title()
        return wincontrol.NAMES.get(low) or re.sub(r"\.exe$", "", exe, flags=re.I).title()

    # ---- helpers

    def _add_tab(self, win: cw.Win, site: str, title: str, showing: bool = True, id_: str = "",
                 playing: bool = False) -> cw.Tab:
        self._n += 1
        key, name = _site(site)
        if showing:
            for t in self.tabs:
                if t.hwnd == win.hwnd:
                    t.showing = False
        t = cw.Tab(win.hwnd, title, key, name, playing, showing,
                   1 + sum(1 for x in self.tabs if x.hwnd == win.hwnd), (42, win.hwnd, self._n),
                   title, id=id_)
        self.tabs.append(t)
        return t

    def _add_win(self, exe: str, title: str, app: str = "") -> cw.Win:
        self._n += 1
        w = cw.Win(self._n, self._n + 5000, exe.lower(), app or self._app(exe), title, 1)
        self.windows.append(w)
        self.saved[w.hwnd] = True
        self._front(w)
        return w

    def _front(self, w: cw.Win) -> None:
        for x in self.windows:
            x.front = x is w
        w.minimized = False
        self.windows.sort(key=lambda x: not x.front)

    def _win(self, w) -> cw.Win | None:
        return next((x for x in self.windows if x.hwnd == w.hwnd), None)

    def _tab(self, t) -> cw.Tab | None:
        if t.rid is not None:
            return next((x for x in self.tabs if x.rid == t.rid), None)
        same = [x for x in self.tabs if x.hwnd == t.hwnd and x.title == t.title]
        return next((x for x in same if x.place == t.place), same[0] if len(same) == 1 else None)

    def _renumber(self, hwnd: int) -> None:
        for i, t in enumerate([t for t in self.tabs if t.hwnd == hwnd]):
            t.place = i + 1

    def _drop_tab(self, t: cw.Tab) -> None:
        mine = [x for x in self.tabs if x.hwnd == t.hwnd]
        at = mine.index(t)
        self.tabs.remove(t)
        mine.remove(t)
        if self.playing and (t.playing or t.title == self.playing["title"]):
            self.playing = None
        if not mine:
            self._drop_win(next(w for w in self.windows if w.hwnd == t.hwnd))
        elif t.showing:
            mine[min(at, len(mine) - 1)].showing = True
        self._renumber(t.hwnd)

    def _drop_win(self, w: cw.Win) -> None:
        self.windows.remove(w)
        self.dialogs.discard(w.hwnd)
        lost = [t for t in self.tabs if t.hwnd == w.hwnd]
        self.lost[w.hwnd] = lost
        self.tabs = [t for t in self.tabs if t.hwnd != w.hwnd]
        if self.playing and (_key(self.playing["where"]) == _key(w.app) or
                             any(t.title == self.playing["title"] for t in lost)):
            self.playing = None
        if w.front:
            up = next((x for x in self.windows if not x.minimized), None)
            if up:
                self._front(up)

    def by_id(self, id_: str):
        """The window or tab with World's id (or the scene's), as it is now."""
        for x in [*self.windows, *self.tabs]:
            if x.id == id_:
                return x
        if self.ids is None:
            return None
        for w in self.windows:
            if self.ids._by_key.get(("w", w.hwnd, w.pid)) == id_:
                return w
        for t in self.tabs:
            if self.ids._by_key.get(("t", t.hwnd, tuple(t.rid or ()))) == id_:
                return t
        return None

    def he(self, what: str, id_: str) -> None:
        """His own hand, between two turns."""
        x = self.by_id(id_)
        if x is None:
            raise KeyError(id_)
        if what == "front":
            self._front(x)
        elif what == "tab":
            for t in self.tabs:
                if t.hwnd == x.hwnd:
                    t.showing = t is x
            self._front(self._win(x))
        elif what == "close":
            self._drop_tab(x) if isinstance(x, cw.Tab) else self._drop_win(x)
        else:
            raise ValueError(what)

    def comes(self) -> None:
        """What appears by itself, by the made-up clock."""
        for x in [x for x in self.later if x["at"] <= self.t]:
            self.later.remove(x)
            at, _, name = x["in"].partition("/")
            if name:
                self.chats[at][name] += "\n" + x["text"]
            if not name or self.chat_open.get(at) == name:
                self.pages[at] = f"{self.pages.get(at, '')}\n{x['text']}"

    def load(self, at: str, to: str) -> bool:
        """One part more of a long page, when it is scrolled the way it grows. False: it has no more."""
        m, n = self.more.get(at), self.loaded.get(at, 0)
        if m is None or n >= len(m["parts"]) or to not in {"up": ("up", "top"), "down": ("down", "end")}[m["to"]]:
            return False
        part, self.loaded[at] = m["parts"][n], n + 1
        text = part["text"] if isinstance(part, dict) else part
        self.pages[at] = f"{text}\n{self.pages.get(at, '')}" if m["to"] == "up" else f"{self.pages.get(at, '')}\n{text}"
        self.elements.setdefault(at, []).extend(part.get("elements") or [] if isinstance(part, dict) else [])
        return True

    def chat_place(self, at: str) -> str:
        return f"{at}/{self.chat_open[at]}" if at in self.chat_open else at

    def open_chat(self, at: str, name: str) -> None:
        """Another chat of this page or window shows; the one before keeps its draft."""
        was, x = self.chat_open[at], self.by_id(at)
        mine = [at, *(e["id"] for e in self.elements.get(at) or [])]
        self.drafts[self.chat_place(at)] = {b: self.boxes.pop(b) for b in mine if b in self.boxes}
        self.chat_open[at], self.pages[at] = name, self.chats[at][name]
        self.boxes.update(self.drafts.pop(self.chat_place(at), {}))
        if x is not None and was.lower() in x.title.lower():
            x.title = re.sub(re.escape(was), lambda m: name, x.title, flags=re.I)

    # ---- control_world.PC's interface: reading

    def clock(self) -> float:
        return self.t

    def inside(self, x, sure=True):
        """What stands in it: self.holds[hwnd or tab rid] = {...} or None (not readable)."""
        return self.holds.get(getattr(x, "rid", None) or x.hwnd, {"address": "a", "texts": ()})

    def downloading(self, since):
        return self.loading

    def downloads(self) -> dict:
        return dict(getattr(self, "down", {}))

    def last_input(self):
        return self.used

    def sleep(self, s: float) -> None:
        self.t += s

    def front_key(self):
        return next((w.hwnd for w in self.windows if w.front), 0)

    def read(self) -> cw.Raw:
        import copy
        wins = [copy.copy(w) for w in self.windows]
        tabs = [] if self.tabs_fail else [copy.copy(t) for t in self.tabs]
        for x in [*wins, *tabs]:
            x.id = ""
        for t in tabs:
            if self.no_rids:
                t.rid = None
            t.playing = t.playing or bool(self.playing and t.site and t.title and
                                          t.title == self.playing["title"])
        return cw.Raw(wins, tabs, not self.tabs_fail)

    def slow(self) -> cw.Slow:
        def line(p):
            return f"{p['where']} ({p['title']})" if p["title"] else p["where"]
        return cw.Slow(list(self.screens), [line(self.playing)] if self.playing else [],
                       [line(self.paused)] if self.paused else [], self.level, self.muted)

    def timers(self) -> list[str]:
        return [f"{t['minutes']:g} minutes" + (f", {t['name']}" if t.get("name") else "") +
                (f", reminder: {t['text']}" if t.get("text") else "") for t in self.timers_list]

    def timer_ids(self) -> list[str]:
        return [t["id"] for t in self.timers_list]

    today = datetime(2026, 12, 22, 10, 0)              # a Tuesday morning

    def now(self) -> datetime:
        return self.today

    def timer_records(self) -> list[dict]:
        return [{**t, "kind": "reminder" if t.get("text") else "timer", "label": f"the reminder to {t['text']}" if t.get("text") else
                 f"the {t.get('name') or format(t['minutes'], 'g') + ' minutes'} timer"} for t in self.timers_list]

    def timer_put_back(self, records: list[dict]) -> None:
        self.timers_list += [{k: v for k, v in r.items() if k not in ("kind", "label", "words")} for r in records]

    def remind_on(self, when: datetime, text: str) -> str:
        self.log.append(("timer", "remind", 0, "", text, f"{when:%Y-%m-%d %H:%M}"))
        self._n += 1
        self.timers_list.append({"id": f"x{self._n}", "minutes": 0, "name": "", "text": text, "at": f"{when:%Y-%m-%d %H:%M}"})
        return f"Reminder set: {text}, {control_timer.when_text(when, self.today.date())}."

    # ---- acting

    def refusal(self, w) -> str:
        if "second brain" in w.title.lower():
            return "That's Second Brain, so I didn't close it."
        if w.exe in ("pythonw.exe", "python.exe"):
            return "That's me. Say \"shut down\" to turn me off."
        return ""

    def is_folder(self, path: str) -> bool:
        return "." not in re.split(r"[\\/]", path)[-1]

    def fits(self, kind: str, name: str, x) -> bool:
        return False

    def launch(self, kind: str, name: str, new: bool) -> str:
        k = re.sub(r"^(?:the|my) ", "", _key(name))
        self.log.append(("open", kind, name))
        if k in self.deaf:
            return ""
        if kind in ("app", "site"):
            app = next((a for a in self.apps if a == k), None)
            if k == "claude" and not new:        # as tools._open_claude: an open Claude tab, an empty tab, then the app
                t = next((t for t in self.tabs if t.site == "claude"), None)
                if t is not None or any(t.title == "New Tab" for t in self.tabs):
                    self._show(t) if t is not None else self._page("claude", "Claude")
                    return "page"
            if kind == "app" and app:
                w = next((w for w in self.windows if w.exe == self.apps[app].lower()), None)
                if w is not None and not new:
                    self._front(w)
                else:
                    self._add_win(self.apps[app], app.title())
                return ""
            key, shown = _site(name)
            t = next((t for t in self.tabs if key and t.site == key), None)
            if t is not None and not new:
                self._show(t)
                return "page"
            if key in SITES or "." in name:
                self._page(name, shown)
                return "page"
            raise cw.Problem(f"I couldn't find an app or a site called {name}.")
        if kind == "address":
            if not re.search(r"\w\.\w", name) or re.match(r"(?:javascript|file|data):", name):
                raise cw.Problem("That isn't an address I can open.")
            self._page(name, _site(name)[1])     # an AI chat's start page has its name as title
            return "page"
        if kind == "folder" and k.removesuffix(" folder") in FOLDERS:
            name = k.removesuffix(" folder").title()
            w = next((w for w in self.windows if w.exe == "explorer.exe" and
                      _key(w.title) == _key(name)), None)
            self._front(w) if w else self._add_win("explorer.exe", name)
            return ""
        path = next((f["path"] for f in self.files if f["path"] == name), "")
        if not path:
            hit = self.find(name, "", kind, "best")
            if not hit:
                raise cw.Problem(f'I couldn\'t find "{name}".')
            path = hit[0]["path"]
        leaf = re.split(r"[\\/]", path)[-1]
        ext = leaf.rsplit(".", 1)[-1].lower() if "." in leaf else ""
        exe = {"docx": "winword.exe", "doc": "winword.exe", "xlsx": "excel.exe", "csv": "excel.exe",
               "pptx": "powerpnt.exe", "txt": "notepad.exe", "mp4": "vlc.exe", "mkv": "vlc.exe",
               "mp3": "vlc.exe", "rtf": "winword.exe", "odt": "winword.exe", "ods": "excel.exe",
               **dict.fromkeys(("jpg", "jpeg", "png", "webp", "gif", "heic"), "photos.exe"),
               **dict.fromkeys(("exe", "msi", "bat"), leaf.lower()),
               "": "explorer.exe"}.get(ext, cw.browser())
        if exe == cw.browser():
            self._page("", leaf, leaf)
            return "page"
        w = next((w for w in self.windows if w.exe == exe and leaf.lower() in w.title.lower()), None)
        self._front(w) if w else self._add_win(exe, f"{leaf} - {self._app(exe)}" if ext else leaf)
        return ""

    def _page(self, site: str, title: str, page: str = "") -> cw.Tab:
        win = next((w for w in self.windows if w.exe == cw.browser()), None) or \
            self._add_win(cw.browser(), cw.called())
        t = next((t for t in self.tabs if t.title == "New Tab"), None)       # an empty tab is used first (browser.open_page)
        if t is not None:
            t.site, t.site_name = _site(site)
            t.title = t.name = page or title
            self._show(t)
            return t
        t = self._add_tab(win, site, page or title)
        self._front(win)
        return t

    def was_in(self, t) -> None:
        pass

    def address(self, t) -> str:
        return ""

    def send_tab(self, t, url: str) -> bool:
        x = self._tab(t)
        self.log.append(("send_tab", t.id, url))
        x.title = x.name = f"New chat - {x.site_name}"
        self.boxes.pop(t.id, None)
        self.pages.pop(t.id, None)
        self._show(x)
        return True

    def close_quiet(self, t) -> bool:
        self.log.append(("tidied", t.id))
        self._drop_tab(self._tab(t))
        return True

    def _show(self, t: cw.Tab) -> None:
        for x in self.tabs:
            if x.hwnd == t.hwnd:
                x.showing = x is t
        self._front(self._win(t))

    def show_tab(self, t) -> str:
        x = self._tab(t)
        if x is None:
            return "That tab isn't open any more."
        if t.id in self.stuck:
            return ""
        self.log.append(("switch", t.id))
        self._show(x)
        return ""

    def bring(self, w) -> str:
        x = self._win(w)
        if x is None:
            return "That window isn't open any more."
        if w.id in self.stuck:
            return ""
        self.log.append(("switch", w.id))
        self._front(x)
        return ""

    def close_window(self, w) -> str:
        x = self._win(w)
        self.log.append(("close", w.id))
        if x is not None and self.saved.get(x.hwnd, True):
            self._drop_win(x)
        elif x is not None:
            self._front(x)                 # "Do you want to save?"
            self.dialogs.add(x.hwnd)
        return ""

    def unsaved(self, w) -> bool:
        return not self.saved.get(w.hwnd, True)

    def asking(self, w) -> bool:
        return w.hwnd in self.dialogs

    def answer(self, w, button: str) -> None:
        """A button of the "Do you want to save?" dialog of this window."""
        x = self._win(w)
        self.dialogs.discard(w.hwnd)
        if x is not None and button != "Cancel":
            self.saved[x.hwnd] = True            # saved, or he let it go
            self._drop_win(x)

    def close_tab(self, t) -> tuple[str, str]:
        x = self._tab(t)
        self.log.append(("close", t.id))
        if x is None:
            return "", ""
        self._drop_tab(x)
        return "", f"https://{x.site or 'page'}.example/{x.place}"

    def reopen(self, x, url: str, newest: bool) -> str:
        self.log.append(("reopen", x.id))
        if isinstance(x, cw.Tab):
            win = next((w for w in self.windows if w.hwnd == x.hwnd), None) or \
                next((w for w in self.windows if w.exe == cw.browser()), None) or \
                self._add_win(cw.browser(), cw.called())
            self._add_tab(win, x.site_name or x.site, x.title)
            self._front(win)
        else:
            new = self._add_win(x.exe, x.title, x.app)
            for t in self.lost.get(x.hwnd, []):
                self._add_tab(new, t.site_name or t.site, t.title, t.showing)
        return ""

    def placement(self, w):
        return (w.screen, w.minimized, w.side)

    def place(self, w, to: str, screen: int | None) -> str:
        x = self._win(w)
        if w.id in self.stuck:
            return ""
        self.log.append(("arrange", w.id, to, screen))
        if screen:
            x.screen = screen
        if to == "minimise":
            x.minimized = True
            if x.front:
                x.front = False
                up = next((y for y in self.windows if not y.minimized), None)
                if up:
                    self._front(up)
            return ""
        x.minimized = False
        x.side = to if to in ("left", "right", "full") else "" if to == "restore" else x.side
        self._front(x)
        return ""

    def put_back(self, w, p) -> None:
        x = self._win(w)
        if x is not None:
            x.screen, x.minimized, x.side = p

    def play_tab(self, t) -> None:
        self.log.append(("play", t.id))
        self.playing = {"where": t.site_name, "title": t.title}

    def media(self, do: str, what: str, seconds) -> str:
        self.log.append(("media", do, what))
        def is_it(p):
            return p is not None and (not what or _key(what) in _key(p["where"] + " " + p["title"])
                                      or _key(p["where"]) in _key(what)
                                      or _key(what) in ("music", "song", "video", "it"))
        if do == "pause":
            if not is_it(self.playing):
                return f"{what.title() or 'Nothing'} isn't playing." if what else "Nothing is playing."
            self.playing, self.paused = None, self.playing
        elif do == "play":
            if self.playing is not None and is_it(self.playing):
                return f"{self.playing['where']} is already playing."
            if not is_it(self.paused):
                return "Nothing is paused right now."
            self.playing, self.paused = self.paused, None
        elif do in ("next", "previous"):
            if self.playing is None:
                return "Nothing is playing."
            self.playing = dict(self.playing, title=f"{do} after {self.playing['title']}")
        return ""

    def play(self, query: str, where: str, newest: bool) -> str:
        self.log.append(("play", query, where))
        name = _site(where)[1] or where.title()
        self.playing, self.paused = {"where": name, "title": query}, None
        if where == "spotify":
            w = next((w for w in self.windows if w.exe == "spotify.exe"), None)
            self._front(w) if w else self._add_win("Spotify.exe", query)
        else:
            self._page(where, name, query)
        return ""

    def volume(self, level, by, app: str):
        now = self.app_levels.get(app, 100) if app else self.level
        new = max(0, min(100, level if level is not None else now + by))
        self.log.append(("volume", app, new))
        if app:
            self.app_levels[app] = new
        else:
            self.level, self.muted = new, False
        return now, new

    def mute(self, on: bool) -> None:
        self.log.append(("mute", on))
        self.muted = on

    def search(self, query: str, site: str) -> str:
        name = _site(site)[1] or "Google"
        self.log.append(("search", name, query))
        self.searched.append({"site": name, "query": query})
        self._page(name, name, f"{query} - {name}")
        return name

    def has(self, kind: str, name: str) -> bool:
        k = _key(re.sub(r"^(?:the|my) ", "", name.lower()))
        if kind == "site":
            return _site(name)[0] in SITES
        return k in self.apps if kind == "app" else kind == "folder" and k.removesuffix(" folder") in FOLDERS or any(
            _key(re.split(r"[\\/]", f["path"])[-1]) == k for f in self.files)

    def stamp(self, path: str):
        f = next((f for f in self.files if f["path"] == path), None)
        return None if f is None else (f["size"], f["days"], f.get("other"))

    def publisher(self, path: str) -> str:
        return next((f.get("publisher") or "" for f in self.files if f["path"] == path), "")

    def find(self, name: str, folder: str, kind: str, pick: str) -> list[dict]:
        words = [w for w in _key(name).split() if w not in ("the", "my", "file", "folder", "a")]
        hits = []
        for f in self.files:
            path = f["path"]
            is_dir = self.is_folder(path)
            if folder and _key(folder).removesuffix(" folder") not in _key(path) and \
                    ("/" in path or "\\" in path):
                continue
            if kind == "folder" and not is_dir or kind not in ("any", "folder") and is_dir or \
                    kind in ("document", "video", "audio") and control_fetch.kind_of(path):
                continue
            n = sum(1 for w in words if w in _key(path))
            if words and not n:
                continue
            hits.append((n, f))
        if words:                                   # as many of the words as the best one has
            most = max((n for n, _ in hits), default=0)
            hits = [h for h in hits if h[0] == most]
        order = {"newest": lambda h: h[1]["days"], "biggest": lambda h: -h[1]["size"]}.get(
            pick, lambda h: -h[0])
        return [{"path": f["path"], "score": n / max(1, len(words)), "folder": self.is_folder(f["path"]),
                 "size_text": f"{f['size']} MB" if f["size"] else "", "when": "", "mtime": -f["days"]}
                for n, f in sorted(hits, key=order)]

    def timer(self, do: str, seconds: int, name: str, text: str, at: str, every: bool) -> str:
        self.log.append(("timer", do, seconds, name, text, at))
        if do in ("set", "remind"):
            if seconds < 1 and not at:
                raise cw.Problem("How long should the timer be?")
            if do == "remind" and not text:
                raise cw.Problem("What should I remind you about?")
            self._n += 1
            self.timers_list.append({"id": f"x{self._n}", "minutes": seconds / 60, "name": name,
                                     "text": text, "at": at})
            return "Reminder set." if do == "remind" else f"Timer set: {seconds / 60:g} minutes."
        if do == "cancel":
            if not self.timers_list:
                return "No timers running."
            if every or len(self.timers_list) == 1:
                self.timers_list.clear()
                return "Cancelled."
            hit = [t for t in self.timers_list if name and _key(name) in _key(t["name"] + t["text"])]
            if not hit:
                return "You have several running. Say which one."
            self.timers_list.remove(hit[0])
            return f"Cancelled the {name} timer."
        return "; ".join(self.timers()) or "No timers running."

    def timer_drop(self, tid: str) -> bool:
        self.log.append(("timer", "cancel", 0, "", "", ""))
        n = len(self.timers_list)
        self.timers_list = [t for t in self.timers_list if t["id"] != tid]
        return len(self.timers_list) < n

    def note(self, text: str) -> str:
        if not self.brain_on:
            raise cw.Problem("Second Brain, where his notes go, isn't on. A new Notepad window "
                             "can take the note instead.")
        self.log.append(("note", text))
        self.notes.append(text)
        return "Noted in Second Brain."


class FakeWorld(cw.World):
    """The real World on a FakePC; the scene's own ids stay."""

    def __init__(self, scene: dict | None = None, pc: FakePC | None = None):
        super().__init__(pc=pc or FakePC(scene))
        for w in self.pc.windows:
            self._ids.seed(("w", w.hwnd, w.pid), w.id)
        for t in self.pc.tabs:
            self._ids.seed(("t", t.hwnd, tuple(t.rid)), t.id)
        self.pc.ids = self._ids
        self.pc.world = self


# ---- stand-ins for the parts that see and touch the page ----------------------------------------
# They offer Claude the very specs of jarvis/control_see.py and control_hands.py and do the plain
# thing on the scene's pages and elements; the real parts' own rules have their own tests.

ON_SCREEN = 900        # characters a picture shows: what is further down is not on it
# What an app with unsaved work shows when it is closed. Nothing behind it can be used till then.
SAVE_DIALOG = ({"id": "e91", "label": "Save", "role": "button"},
               {"id": "e92", "label": "Don't Save", "role": "button"},
               {"id": "e93", "label": "Cancel", "role": "button"})
BOXES = {"edit", "box", "textbox", "searchbox"}


@Marks.register                              # stands for World, See or Hands
class _OnPage:
    def __init__(self, pc: FakePC, world: FakeWorld):
        self.pc, self.world = pc, world
        self._were: list[tuple] = []             # (box, what stood in it) before each writing

    def run(self, name: str, args: dict, said: str = "", cancel=None) -> Done:
        if cancel is not None and cancel.is_set():
            return Done(False, "Stopped.")
        do = getattr(self, "_t_" + name, None)
        if do is None:
            return Done(False, f"There is no action called {name}.")
        return do(args or {})

    def here(self, window: str = "") -> str:
        s = self.world.snapshot()
        x = s.get(window) if window else None
        if isinstance(x, cw.Win):
            return next((t.id for t in s.tabs if t.window == x.id and t.showing), x.id)
        return x.id if x is not None else s.looking_at()

    def dialog(self, at: str = "") -> cw.Win | None:
        """The window whose "Do you want to save?" covers this page, or None."""
        x = self.world.snapshot().get(at or self.here())
        return x if isinstance(x, cw.Win) and self.pc.asking(x) else None

    def items(self, at: str = "") -> list[dict]:
        if self.dialog(at):
            return [dict(e) for e in SAVE_DIALOG]
        return self.pc.elements.get(at or self.here()) or []

    def text(self, at: str) -> str:
        """The page's words as they are now, with what was written on it and sent from it."""
        w = self.dialog(at)
        if w is not None:
            return f"Want to save your changes to {re.sub(r' - [^-]*$', '', w.title)}?"
        self.pc.comes()
        own, place = self.pc.boxes.get(at, ""), self.pc.chat_place(at)
        came = self.pc.replies.get(place) or []
        if own and (self.chat(at) or isinstance(self.world.snapshot().get(at), cw.Tab)):
            own = f"[box] {'Type a message' if self.chat(at) else 'Text'}: {own}"
        return "\n".join(t for t in (self.pc.pages.get(at, ""), *(
            f"You: {m}" + (f"\n{came[i]}" if i < len(came) else "") for i, m in enumerate(self.pc.sent.get(place, ()))), own) if t)

    def url(self, x) -> str:
        if not isinstance(x, cw.Tab):
            return ""
        site = x.site or "page"
        return "https://" + (HOSTS.get(site) or (
            site if "." in site else site.replace(" ", "") + ".com")) + "/"

    def chat(self, at: str) -> bool:
        from jarvis import agent
        x = self.world.snapshot().get(at)
        return x is not None and agent.classify(getattr(x, "exe", cw.browser()), x.title,
                                                self.url(x))[0] == "chat"

    def ai(self, at: str) -> bool:
        """A chat with an AI, by the hosts and programs that the typing goes by."""
        from jarvis import typer
        x = self.world.snapshot().get(at)
        return x is not None and (str(getattr(x, "exe", "")).lower() in typer.AI_EXES or
                                  typer._on_host(typer._host(self.url(x)), typer.AI_HOSTS))

    def value(self, e: dict) -> str:
        return str(self.pc.boxes.get(e["id"], e.get("value") or ""))

    def did(self, *what) -> None:
        self.pc.log.append(what)


class FakeSee(_OnPage):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.told: set = set()        # his questions about something else, said once to Claude
        self.last: tuple = ((), -999.0)                  # as See._read_last
        self.asked: dict = {}         # his order and the page -> did he say yes to reading it?
        self._lock, self._times = threading.Lock(), OrderedDict()        # for See._order

    said: object = None            # his words: a private page is read only when they ask for it

    def run(self, name: str, args: dict, said: str = "", cancel=None) -> Done:
        from jarvis import control_see
        from jarvis.control_parts import PRIVATE, Step
        self.said = said
        control_see.See._order(self, said)
        done = super().run(name, args, said, cancel)
        if isinstance(done.text, control_see.Maybe):     # as See._whether: asked once, a yes opens it
            page, line = self._page_of(self.here(str((args or {}).get("window") or ""))), done.text.line
            if isinstance(done.text, control_see.Other) and page not in self.told:
                self.told.add(page)
                return done
            if page in self.asked:
                return Done(False, f"{control_see.NO_READ}: he was asked and didn't say yes.")
            self.asked[page] = False
            return Done(False, str(done.text), ask=line, step=Step("B", line, easy="read"), go=lambda: (
                self.asked.update({page: True}), Done(True, "He said yes: look again now."))[1])
        kinds = self._kinds(self.here(str((args or {}).get("window") or "")))[0] \
            if done.ok or done.untrusted else ()
        if kinds:                        # as control_see.See.run says it
            done.label, done.untrusted = f"{PRIVATE}: {kinds[0]}", True
            if done.ok:
                self.last = self._page_of(self.here(str((args or {}).get("window") or "")))[1:], time.monotonic()
        return done

    def _page_of(self, at: str) -> tuple:
        """What a yes is good for, by the real rule: his words, when he said them, the window
        and the site. The same words later are a new order."""
        from jarvis import control_see
        x = self.world.snapshot().get(at)
        return control_see.See._order(self, self.said), getattr(x, "window", at), self._kinds(at)[1]

    def front_boxes(self, limit: float = 0) -> str:
        from jarvis import control_see as cs
        got = self.front_names("press this button")          # words that point at the page, as See._front_text without words
        return "" if got in (cs.PAGE_LINE, cs.PRIVATE_FRONT) else cs.only_boxes(got)

    def peek(self, said) -> Done | None:
        at = self.here()
        if not at or self._kinds(at)[0] or not self.text(at):
            return None
        done = _OnPage.run(self, "look", {"what": "page"}, said)
        return done if done.ok and not done.image and not done.label else None

    def front_names(self, said="", limit: float = 0) -> str:
        from jarvis import control_see as cs
        at, way = self.here(), cs.points(said)
        items = self.items(at) if at else []
        if not at or way == "no":
            return cs.PAGE_LINE
        if self._kinds(at)[0] or cs.shows_money([*self.text(at).split("\n"), *(e["label"] for e in items)]):
            return cs.PRIVATE_FRONT
        if not items or way == "maybe" and not cs.named_there(said, [e["label"] for e in items]):
            return cs.PAGE_LINE
        return cs.mask(cs.front_text("", [(e["id"], e.get("role", "link"), e["label"], []) for e in items[:cs.FRONT_MOST]],
                                     len(items) - cs.FRONT_MOST), False)

    def _kinds(self, at: str) -> tuple[tuple, str]:
        """(what kind of private page or window this is, its address)."""
        from jarvis import control_see
        x = self.world.snapshot().get(at)
        if not isinstance(x, cw.Tab):
            return control_see.window_kinds(x.exe, x.title), ""
        site = x.site or "page"
        url = f"https://{HOSTS.get(site) or (site.replace(' ', '.') if ' ' in site else site + '.com')}/"
        return control_see.window_kinds(cw.browser(), f"{x.title} - {cw.called()}") + control_see.url_kinds(url), url

    def _words(self, at: str) -> str:
        """The page's text as it may leave the PC: codes and card numbers are hidden."""
        from jarvis import control_see
        return control_see.mask(self.text(at), bool(self._kinds(at)[0]))

    def specs(self) -> list[dict]:
        from jarvis import control_see
        return [dict(s) for s in (*control_see.SPECS, control_wait.SPEC)]

    def _t_watch(self, a: dict) -> Done:
        """The real rules on the made-up clock."""
        def sleep(stop, s: float) -> bool:
            self.pc.sleep(s)
            self.pc.comes()                      # the chats go on, also behind another tab
            return stop.is_set()
        return control_wait.Waits(self, self.world, self.pc.clock, sleep=sleep).run(a, self.said)

    def glance(self, id_: str, said, cancel=None):
        return control_wait.Glance(tuple(self.text(id_).split("\n")),
                                   frozenset(e["label"] for e in self.items(id_) if e.get("role") == "button"))

    def _lines(self, items: list[dict], at: str) -> str:
        """As the real one: a box with what stands in it, none on a sign-in page."""
        from jarvis import control_see
        kinds, out = self._kinds(at)[0], []
        for e in items:
            line, v = f"{e['id']} {e.get('role', 'link')} \"{e['label']}\"", self.value(e)
            if v and (e["id"] in self.pc.boxes or str(e.get("role") or "").lower() in BOXES):
                line += f' = "{control_see.UNREAD if "sign-in" in kinds else control_see.mask(v, bool(kinds))}"'
            out.append(line)
        return "\n".join(out)

    def _to_click(self, at: str) -> str:
        """The last line of a page that was read, as control_see.See._to_click says it."""
        n = len(self.items(at))
        if not n or not isinstance(self.world.snapshot().get(at), cw.Tab):
            return ""
        return f"\nThe page has {n} control{'s' * (n != 1)} (buttons, links, filters, boxes): " \
               "elements lists them, with match only some."

    def _instead(self, at: str, want: str, why: str) -> Done | None:
        """No hit: the nearest controls there are, chosen by the real control_see.instead."""
        from jarvis import control_see
        roles = {"edit": "box", "textbox": "box", "searchbox": "box", "checkbox": "tick",
                 "combobox": "choice", "dropdown": "choice"}
        private, items = bool(self._kinds(at)[0]), self.items(at)
        got, total = control_see.instead(
            [(control_see.mask(e["label"], private), roles.get(e.get("role", "link"),
                                                               e.get("role", "link")), "")
             for e in items], want)
        if not got:
            return None
        rows = [control_see.mask(self._lines([items[i]], at), private) + (f" x{n}" if n > 1 else "")
                for i, n in got]
        return Done(False, f"{why} ({total} in all{', the nearest first' * (total > 1)}):\n" +
                    "\n".join(rows), untrusted=True)

    def _place(self, a: dict) -> tuple[str, str]:
        """(id of what is read, "") or ("", why not): the rules of the real one
        (control_see.See._hwnd, closed)."""
        from jarvis import control_see
        s, wid = self.world.snapshot(), str(a.get("window") or "").strip().lower()
        x = s.get(wid or s.looking_at())
        if x is None:
            return "", f"There is no {wid} any more." if wid else "Nothing is in front."
        if isinstance(x, cw.Tab) and not x.showing:
            return "", f"{x.id} is a tab that isn't showing: switch to it first, then look."
        win = x if isinstance(x, cw.Win) else s.get(x.window)
        if win is not None and win.minimized:
            return "", f"{x.id} is minimized: bring it up first, then look."
        at = self.here(x.id)
        kinds, url = self._kinds(at)
        why = control_see.closed(kinds, self.said, url, at == s.looking_at())
        if isinstance(why, control_see.Maybe) and (self.asked.get(self._page_of(at)) or not isinstance(
                why, control_see.Other) and at == s.looking_at() and control_see.asks_on(
                    self.said, self._page_of(at)[1:], self.last, time.monotonic())):
            why = ""
        return ("", why) if why else (at, "")

    def _part(self, text: str, k) -> tuple[str, str]:
        """(the part's text, its note) or ("", why not)."""
        from jarvis.control_see import TEXT_BUDGET
        parts = [[]]
        for ln in text.split("\n"):
            if parts[-1] and sum(map(len, parts[-1])) + len(ln) > TEXT_BUDGET:
                parts.append([])
            parts[-1].append(ln)
        k = max(1, int(k or 1))
        if k > len(parts):
            return "", f"The text has {len(parts)} parts, there is no part {k}."
        return "\n".join(parts[k - 1]), \
            f"Part {k} of {len(parts)}; look with part for the rest. " if len(parts) > 1 else ""

    def _t_look(self, a: dict) -> Done:
        at, why = self._place(a)
        if not at:
            return Done(False, why)
        what, x = a.get("what") or "page", self.world.snapshot().get(at)
        if what in ("page", "window", "picture"):
            self.pc.looked.append((self.pc.chat_place(at), self.pc.loaded.get(at, 0)))
        head, text = f"{at} {cw.label(x)}", self._words(at)
        if what == "selection":
            from jarvis import control_see
            text = control_see.mask(self.pc.pages.get("selection", ""))
            return Done(bool(text), f"Selected in {head}:\n{text}" if text else
                        "Nothing is selected, and the cursor is in no text box.", untrusted=bool(text))
        if what == "video" and not (isinstance(x, cw.Tab) and x.site == "youtube"):
            return Done(False, "The page in front is not a YouTube video.")
        if what == "video" and not text.strip():
            return Done(False, "This video has no captions that I can read, so I don't know what "
                               "is said in it.")
        if what == "window" and self.items(at):
            text += "\n" + self._lines(self.items(at), at)
        if what == "picture" or not text.strip():      # the real one sends a picture then
            seen = text[:ON_SCREEN].strip()
            return Done(True, f"Read from a picture of {head}. It shows only what is on screen now; "
                              "say so if something can't be made out.\n" +
                        (seen or "(In the picture: no words that can be made out.)") +
                        self._to_click(at), untrusted=True)
        text, note = self._part(text, a.get("part"))
        return Done(True, f"{note}{head}:\n{text}{self._to_click(at)}", untrusted=True) \
            if text else Done(False, note)

    def _t_elements(self, a: dict) -> Done:
        from jarvis.control_see import ELEMENTS_CAP, _speaks
        at, why = self._place(a)
        if not at:
            return Done(False, why)
        items, want = self.items(at), str(a.get("match") or "").strip()
        if want:
            items = [e for e in items if _speaks(e["label"], want)]
        if not items:
            other = self._instead(at, want, "Nothing to click has those words. What there is") \
                if want else None
            return other or Done(False, f'Nothing to click has the words "{want}".' if want else
                        "This window shows nothing to click that Windows can name; a picture may help.")
        k = max(1, int(a.get("part") or 1))
        piece = items[(k - 1) * ELEMENTS_CAP:k * ELEMENTS_CAP]
        if not piece:
            return Done(False, "There are no more elements.")
        left = len(items) - (k - 1) * ELEMENTS_CAP - len(piece)
        return Done(True, (f"{left} more: part {k + 1}, or use match.\n" if left > 0 else "") +
                    self._lines(piece, at), untrusted=True)

    def _t_find(self, a: dict) -> Done:
        from jarvis import control_see
        at, why = self._place(a)
        if not at:
            return Done(False, why)
        q = str(a.get("text") or "").strip()
        if not q:
            return Done(False, "Say what to look for.")
        hits = control_see.search([control_see.Line(ln, None) for ln in
                                   self._words(at).splitlines() if ln.strip()], q)
        if hits:
            return Done(True, "\n".join(words for _, words in hits[:8]), untrusted=True)
        return self._instead(at, q, "No text about that. What can be clicked or filled in") or \
            Done(False, f'Nothing about "{q}".')


class FakeHands(_OnPage):
    """control_hands' tools on the scene's pages. What happens is plain (a line in pc.clicked,
    pc.typed, pc.log), but whether it happens is decided by the REAL Hands: its own checks run
    first, so it asks, refuses and does a confirmed step once just as on his PC. A scene's
    element may say "role" (button, link, edit, checkbox ...), "value" and "ticked"; without a
    role it is a box when something is typed into it, else a button. "address": a link's.
    pc.facts: what he told Jarvis about himself; pc.cells: what the Excel sheet holds.
    asks = False: plain doing, no question and no refusal (to test a judge, not Jarvis)."""

    asks = True

    ROLES = {"button": "ButtonControl", "link": "HyperlinkControl", "edit": "EditControl",
             "box": "EditControl", "textbox": "EditControl", "searchbox": "EditControl",
             "checkbox": "CheckBoxControl", "radio": "RadioButtonControl",
             "combobox": "ComboBoxControl", "dropdown": "ComboBoxControl",
             "slider": "SliderControl", "menuitem": "MenuItemControl", "tab": "TabItemControl",
             "image": "ImageControl", "row": "ListItemControl"}
    _real = None

    def run(self, name: str, args: dict, said: str = "", cancel=None) -> Done:
        if not self.asks:
            return super().run(name, args, said, cancel)
        if self._real is None:
            self._real = self._rules()
        return self._real.run(name, args, said, cancel)

    def unnamed(self, name: str, args: dict, said, cancel=None):
        """A step that wasn't foreseen, in words for him: as the real Hands say it."""
        if not self.asks:
            return False, "", None
        if self._real is None:
            self._real = self._rules()
        return self._real.unnamed(name, args, said, cancel)

    def last_text(self) -> str:
        return self._real.last_text() if self._real is not None else ""

    def _rules(self):
        """The real Hands with this class's plain doing in place of the clicks and keys."""
        import re as _re

        from jarvis import control_hands as ch
        fake, pc = self, self.pc

        class Sheet:                                 # Excel, for the real cells tool
            def __init__(self):
                self.v = pc.__dict__.setdefault("cells", {})

            def where(self):
                return next(w.title for w in pc.windows if w.exe == "excel.exe"), "Sheet1"

            def ready(self):
                return True

            def places(self):
                return [self.where()]

            def on(self, where):
                return self if where == self.where() else None

            def shown(self, cell):
                return str(self.v.get(cell, ""))

            def held(self, cell):
                return "it holds a formula" if self.shown(cell).startswith("=") else ""

            def snap(self, area):
                return self.read(area)

            def restore(self, area, was):
                self.write(area, was)
                return self.read(area) == was

            def last_row(self, cell):
                rows = [int(m[1]) for k in self.v if (m := _re.search(r"(\d+)$", k))]
                return max(rows, default=0)

            @staticmethod
            def _in(area):
                a, _, z = area.partition(":")
                col = _re.match(r"[A-Z]+", a)[0]
                return [f"{col}{r}" for r in range(int(a[len(col):]), int((z or a)[len(col):]) + 1)]

            def read(self, area):
                return [self.v.get(c, "") for c in self._in(area)]

            def write(self, area, values):
                for c, v in zip(self._in(area), values):
                    self.v[c] = v
                    fake._write(c, v)

            def fill_down(self, area):
                cells = self._in(area)
                for c in cells[1:]:
                    self.v[c] = self.v[cells[0]]
                fake.did("fill down", area)

        class Desk:                                  # what the real checks read
            def __init__(self):
                self.down = {}

            def _front(self):
                s = fake.world.snapshot()
                x = s.get(fake.here())
                return x, s.get(x.window) if isinstance(x, cw.Tab) else x

            def foreground(self):
                win = self._front()[1]
                return win.hwnd if win is not None else 0

            def exe(self, hwnd):
                win = self._front()[1]
                return win.exe if win is not None else ""

            def title(self, hwnd):
                x, _ = self._front()
                if self.is_dialog(hwnd):             # the dialog is a window of its own
                    return ch._APP_NAMES.get(x.exe, (x.app,))[-1]
                return "" if x is None else f"{x.title} - {cw.called()}" if isinstance(x, cw.Tab) else x.title

            def url(self, hwnd):
                return fake.url(self._front()[0])

            def live(self, ref):
                at, use = ref
                if at == "cursor":                   # where he is typing: the page's own box
                    chat = ch.agent.classify(self.exe(0), self.title(0), self.url(0))[0] == "chat"
                    return ch.Live(name="Type a message" if chat else "Text", role="EditControl",
                                   value=pc.boxes.get(fake.here(), ""), readonly=False, lines=True)
                e = fake._el(at)
                if e is None:
                    return None
                role = fake.ROLES.get(str(e.get("role") or "").lower(), "EditControl"
                                      if use == "box" else "CheckBoxControl" if use == "tick"
                                      else "ButtonControl")
                box = role == "EditControl"
                return ch.Live(name=e["label"], role=role, readonly=False if box else None,
                               lines=box and (self.exe(0).lower() in ch.DOCS or fake.ai(fake.here())),
                               value=fake.value(e) if box else e.get("address", "https://www.example.com/a/page" if role ==
                                                                            "HyperlinkControl" else None),
                               ticked=bool(e.get("ticked")) if role == "CheckBoxControl" else None)

            def focused_ref(self):               # an AI chat has the cursor in its box
                return ("cursor", "box") if fake.ai(fake.here()) else None

            def cells(self):
                return Sheet() if any(w.exe == "excel.exe" for w in pc.windows) else None

            def downloads(self):
                return dict(self.down)

            def controls(self, hwnd, *types):
                """(control, its name, its kind) of all on the page of these kinds."""
                got = [((e["id"], ""), e["label"], fake.ROLES.get(str(e.get("role") or "").lower(), "ButtonControl"))
                       for e in fake.items()]
                return [x for x in got if not types or x[2] in types]

            _same = staticmethod(lambda a, b: a[0] == b[0])
            same_window = staticmethod(lambda a, b: a == b)
            is_shell = staticmethod(lambda hwnd: False)
            rect = staticmethod(lambda hwnd: (0, 0, 1200, 900))
            around = staticmethod(lambda ref: [])
            row = staticmethod(lambda ref: "")

            def is_dialog(self, hwnd):
                return fake.dialog() is not None

            def texts(self, hwnd):
                return [fake.text(fake.here())] if self.is_dialog(hwnd) else []

            def same_app(self, hwnd):
                _, win = self._front()
                return [w.title for w in pc.windows if win and w.exe == win.exe and w.hwnd != win.hwnd]

            def boxes(self, hwnd):
                """The open mail's boxes: the page's own lines "To: ...", "Subject: ...", what was
                typed into them, and the text under them."""
                if ch.agent.classify(self.exe(0), self.title(0), self.url(0))[0] != "look":
                    return []
                at = fake.here()
                out = {e["label"]: fake.value(e) for e in fake.items()
                       if fake.ROLES.get(str(e.get("role") or "").lower()) == "EditControl"}
                rest = []
                for line in str((getattr(pc, "pages", None) or {}).get(at) or "").splitlines():
                    m = _re.match(r"\W*(to|cc|bcc|subject)\s*:\s*(.*)$", line, _re.I)
                    if m:
                        out[m[1].capitalize()] = out.get(m[1].capitalize()) or m[2]
                    elif out:
                        rest.append(line)
                return [*out.items(), *([("Message Body", "\n".join(rest))] if rest else [])]
            selected_files = staticmethod(lambda hwnd: [])
            has_focus = staticmethod(lambda ref: True)
            settings_section = staticmethod(lambda hwnd: "System")
            his_input = staticmethod(lambda: 99.0)

        class Rules(ch.Hands):
            def _plain(self, job, do, a):
                self._may_do(job)
                try:
                    return do(a)
                except Exception:                    # half way: it may have happened
                    job.sent = True
                    raise

            def _el(self, job, eid, use=""):
                eid = str(eid or "")
                if eid in job.els:
                    return job.els[eid]
                now = self.desk.live((eid, use))
                if now is None:
                    raise ch.agent.Refused(f"There is no {eid} on the page in front now.")
                el = job.els[eid] = ch.El(eid, (eid, use), self.desk.foreground(), now.name, now.role)
                return el

            def _cursor(self, job):
                ref = ("cursor", "box")
                now = self.desk.live(ref)
                return job.els.setdefault("cursor", ch.El("cursor", ref, self.desk.foreground(),
                                                          now.name, now.role))

            def _t_click(self, job, a):
                el = self._el(job, a.get("id"), "tick" if a.get("how") in ("tick", "untick") else "")
                now, p = self._live(el), self._place(el.hwnd)
                r = self._may_fetch(job, el, now, p)
                self._judge(job, el, now, p, fetching=r is not None)
                done = self._plain(job, fake._t_click, a)
                if r is not None:                    # the file is there at once
                    r.clicks += 1
                    name = f"{el.name}.pdf"
                    self.desk.down[name] = (1, len(self.desk.down) + 1)
                    r.watch.told.add(self.desk.down[name][1])
                    done.text = f"Downloaded \"{name}\"."
                return done

            def _t_type_text(self, job, a):
                el = self._el(job, a["id"], "box") if a.get("id") else self._cursor(job)
                now, p, text = self._live(el), self._place(el.hwnd), str(a.get("text") or "")
                label, w = ch._word(now.name, 40), self.wrote
                kind = self._typable(job, el, now, p, text)
                job.swaps = a.get("mode") == "replace" and w is not None and self._box_of(w, el) and \
                    ch._holds(now.value or "", w.text)
                if job.swaps and self._rewrites(job, text, p, kind, el) and not a.get("enter"):
                    return self._t_rewrite(job, {"text": text})
                self._may_write(job, text, p, kind, label, el)
                done = self._plain(job, fake._t_type_text, {k: v for k, v in a.items() if k != "enter" and (
                    k != "id" or el.ref[0] != "cursor")})
                self.wrote, self.lifted = ch.Wrote(el, p.host, text, "", text), None
                if done.undo is not None:
                    done.undo = self._out_again(self.wrote)
                if not a.get("enter"):
                    return done
                entered = self._run("press_keys", {"keys": "enter", "_in": el}, ch.Job(
                    job.said, job.cancel, els=job.els, skip=job.skip))
                entered.text, entered.changed = f"{done.text} {entered.text}", done.changed
                entered.undo = entered.undo or (None if entered.ok else done.undo)
                return entered

            def _out_again(self, w):
                """The undo of a typed text, and the way back from it, with what the real one remembers."""
                to, full = pc.typed[-1]["in"], pc.boxes.get(pc.typed[-1]["in"])

                def undo():
                    fake._unwrite()
                    self.wrote, self.lifted = None, w
                    return Done(True, "The text is gone again.", undo=again)

                def again():
                    fake._write(to, w.text, full)
                    self.wrote, self.lifted = w, None
                    return Done(True, f"It says \"{w.text}\" again.", undo=undo)
                return undo

            def _t_press_keys(self, job, a):
                p = self._place(self.desk.foreground())
                el = a.get("_in") or (self._cursor(job) if p.page == "chat" or any(
                    t["in"] == fake.here() for t in pc.typed) else None)
                now = self._live(el) if el else None
                kind, f = self._box(el, now, p) if el else ("", None)
                self._may_press(job, str(a.get("keys") or ""), p, el, now, kind, f)
                return self._plain(job, fake._t_press_keys, a)

            def _t_fill(self, job, a):
                for f in a.get("fields") or []:
                    self._el(job, f.get("id"), "tick" if isinstance(f.get("value"), bool) else "box")
                self._plan_fill(job, a.get("fields") or [])
                return self._plain(job, fake._t_fill, a)

            def _t_rewrite(self, job, a):
                new, w = str(a.get("text") or ""), self.wrote
                if w is None or not pc.typed:
                    raise ch.agent.Refused("I haven't typed anything here yet that could be changed.")
                if not new.strip():
                    fake._unwrite()
                    self.wrote = None
                    return Done(True, "The text is gone again.")
                self._typable(job, w.el, self._live(w.el), self._place(w.el.hwnd), new)
                self.wrote = ch.replace(w, text=new)
                return self._plain(job, fake._t_rewrite, a)

            def _t_rename_file(self, job, a):
                path, new = str(a.get("path") or ""), " ".join(str(a.get("name") or "").split())
                path = _re.fullmatch(r"f\d+", path) and self.world.file_path(path) or path
                old = _re.split(r"[\\/]", path)[-1] or "the selected file"
                stem, dot, end = old.rpartition(".")
                full = new if not dot or new.lower().endswith(f".{end.lower()}") else f"{new}.{end}"
                self._may_rename(job, old, stem or old, new, full, path, not path)
                return self._plain(job, fake._t_rename_file, a)

            def _t_slide(self, job, a):
                p = self._place(self.desk.foreground())
                if a.get("id"):
                    el = self._el(job, a["id"])
                    self._judge(job, el, self._live(el), p)
                return self._plain(job, fake._t_slide, a)

            def _t_scroll(self, job, a):
                return self._plain(job, fake._t_scroll, a)

            def _t_next_page(self, job, a):
                self._place(self.desk.foreground())
                return self._plain(job, fake._t_next_page, a)

            def _t_go_to_time(self, job, a):
                self._place(self.desk.foreground())
                return self._plain(job, fake._t_go_to_time, a)

        return Rules(None, self.world, None, desk=Desk(), known=lambda: getattr(pc, "facts", []),
                     sleep=lambda s: None)

    def specs(self) -> list[dict]:
        from jarvis import control_hands
        return control_hands.Hands(None, self.world, None, desk=object()).specs()

    def _el(self, id_) -> dict | None:
        return next((e for e in self.items() if e["id"] == id_), None)

    def _t_click(self, a: dict) -> Done:
        e = self._el(a.get("id"))
        if e is None:
            return Done(False, f"There is no {a.get('id')} on the page in front now.")
        self.pc.clicked.append(e["id"])
        self.did("click", e["id"], e["label"])
        asks = self.dialog()
        if asks is not None:
            self.pc.answer(asks, e["label"])
            return Done(True, f"Clicked \"{e['label']}\" ({e['id']}): the question about "
                              f"{cw.label(asks)} is gone.", changed=[e["id"], asks.id])
        if re.match(r"\W*send\b", e["label"], re.I):
            self._send(True)
        at = self.here()
        if e["label"] in self.pc.chats.get(at, ()):
            self.pc.open_chat(at, e["label"])
        return Done(True, f"Clicked \"{e['label']}\" ({e['id']}).", changed=[e["id"]], box=str(e.get("role") or "").lower() in BOXES)

    def _write(self, to: str, text: str, full: str | None = None) -> None:
        """full: what stands in the box then, when that is more than this text."""
        self._were.append((to, self.pc.boxes.get(to)))
        self.pc.typed.append({"in": to, "text": text})
        self.pc.boxes[to] = text if full is None else full
        self.did("type", to, text)

    def _unwrite(self) -> None:
        """What was typed last is gone, and what stood there before is back."""
        self.pc.typed.pop()
        to, was = self._were.pop() if self._were else ("", None)
        self.pc.boxes.pop(to, None)
        if was is not None:
            self.pc.boxes[to] = was

    def _send(self, button: bool = False) -> None:
        """Enter or Send in a chat: the message stands in the chat, its box is empty. Send in a mail closes its box too."""
        at = self.here()
        if not (self.chat(at) or self.ai(at)):
            if button and getattr(self.world.snapshot().get(at), "site", "") in ("gmail", "outlook"):
                for box in (at, *(e["id"] for e in self.items() if str(e.get("role") or "").lower() in BOXES)):
                    self.pc.boxes.pop(box, None)
            return
        for box in (at, *(e["id"] for e in self.items() if not re.search(r"search", e["label"], re.I))):
            if self.pc.boxes.get(box):
                self.pc.sent.setdefault(self.pc.chat_place(at), []).append(self.pc.boxes.pop(box))

    def _cursor(self, at: str) -> str:
        """Where words go that name no box: a chat keeps the cursor in its one message box, unless he or Jarvis put it
        into another one."""
        boxes = [e["id"] for e in self.items(at) if str(e.get("role") or "").lower() in BOXES]
        mine = [i for i in boxes if not re.search("search", self._el(i)["label"], re.I)]
        last = next((e[1] for e in reversed(self.pc.log) if e[0] in ("click", "type") and e[1] in {*boxes, at}), "")
        return mine[0] if len(mine) == 1 and last in ("", mine[0]) and (self.chat(at) or self.ai(at)) else at

    def _t_type_text(self, a: dict) -> Done:
        if a.get("id") and self._el(a["id"]) is None:
            return Done(False, f"There is no {a['id']} on the page in front now.")
        to, text = str(a.get("id") or self._cursor(self.here())), str(a.get("text") or "")
        was = self.pc.boxes.get(to, "")          # added on a page or in a chat, as the real one
        add = was and (a.get("mode") or ("replace" if a.get("id") else "add")) == "add"
        self._write(to, text, f"{was}{' ' if a.get('id') or self.chat(self.here()) else chr(10)}{text}"
                    if add else text)
        if a.get("enter"):
            self.did("keys", "enter")
            self._send()
        return Done(True, f"Wrote it in {to}.", changed=[to],
                    undo=lambda: (self._unwrite(), Done(True, "The text is gone again."))[1])

    def _t_fill(self, a: dict) -> Done:
        for f in a.get("fields") or []:
            if self._el(f.get("id")) is None:
                return Done(False, f"There is no {f.get('id')} on the page in front now.")
            self._write(f["id"], str(f.get("value")))
            if isinstance(f.get("value"), bool):
                self.pc.boxes.pop(f["id"])           # a tick, no words
                self._el(f["id"])["ticked"] = f["value"]
        return Done(True, "Filled the form. It is not submitted.")

    def _t_rewrite(self, a: dict) -> Done:
        if not self.pc.typed:
            return Done(False, "I typed nothing here yet.")
        to, old, new = *self.pc.typed[-1].values(), str(a.get("text") or "")
        was = self.pc.boxes.get(to, "")
        self._write(to, new, was[:len(was) - len(old)] + new if was.endswith(old) else new)
        return Done(True, "Replaced the text.")

    def _t_press_keys(self, a: dict) -> Done:
        self.pc.keys.append(str(a.get("keys")))
        self.did("keys", a.get("keys"))
        k, asks = str(a.get("keys") or "").lower().replace(" ", ""), self.dialog()
        if asks is not None and k in ("enter", "escape", "esc"):
            self.pc.answer(asks, "Save" if k == "enter" else "Cancel")
        elif k == "enter":
            self._send()
        return Done(True, f"Pressed {a.get('keys')}.")

    def _t_scroll(self, a: dict) -> Done:
        self.pc.scrolled.append((self.here(), a.get("to") or a.get("until") or a.get("id") or "down"))
        self.did("scroll", *self.pc.scrolled[-1])
        at, to = self.here(), "up" if a.get("to") in ("up", "top") else "down"
        if at not in self.pc.more:
            return Done(True, "Scrolled.")
        came = self.pc.load(at, to)
        while came and a.get("until") and str(a["until"]).lower() not in self.text(at).lower() and self.pc.load(at, to):
            pass
        if came and a.get("to") in ("top", "end"):       # as the real one: on, until nothing more loads
            while self.pc.load(at, to):
                pass
            return Done(True, f"Scrolled to the {a['to']}. Nothing more loads: this is the {'start' if to == 'up' else 'end'} of it.")
        return Done(True, "Scrolled, and more of it loaded." if came else "Scrolled. Nothing more loaded: this is the end of it.")

    def _t_next_page(self, a: dict) -> Done:
        self.did("next_page", self.here())
        return Done(True, "The next page shows.")

    def _t_go_to_time(self, a: dict) -> Done:
        self.did("go_to_time", a.get("time"))
        return Done(True, f"The video is at {a.get('time')}.")

    def _t_slide(self, a: dict) -> Done:
        self.did("slide", a)
        return Done(True, "Moved it.")

    def _t_cells(self, a: dict) -> Done:
        self._write(str(a.get("cell")), str(a.get("value")))
        return Done(True, f"{a.get('cell')} is {a.get('value')}.")

    def _t_rename_file(self, a: dict) -> Done:
        was = self.world.file_path(a.get("path")) or str(a.get("path") or "")
        f = next((f for f in self.pc.files if f["path"] == was), None)
        if f is None:
            return Done(False, "That file is not there any more.")
        old = re.split(r"[\\/]", was)[-1]
        ext = old[old.rindex("."):] if "." in old else ""
        new = str(a.get("name") or "").strip()
        new += "" if new.lower().endswith(ext.lower()) else ext
        f["path"] = was[:len(was) - len(old)] + new
        self.did("rename", was, new)
        fid = self.world.file_id(f["path"], was)
        return Done(True, f'Renamed "{old}" to "{new}" ({fid}).', changed=[fid])


def make(scene_world: dict | None = None):
    """(world, see, hands, pc) for a scene's "world"."""
    world = FakeWorld(scene_world)
    pc = world.pc
    return world, FakeSee(pc, world), FakeHands(pc, world), pc


# A small made-up world, for a quick look and the tests here (not one of the talk check's).
EXAMPLE = {
    "windows": [
        {"id": "w1", "exe": "brave.exe", "title": "Lo-fi beats - YouTube - Brave", "front": True},
        {"id": "w2", "exe": "WINWORD.EXE", "title": "Budget 2027.docx - Word", "saved": False},
        {"id": "w3", "exe": "Spotify.exe", "title": "Spotify", "minimized": True}],
    "tabs": [
        {"id": "t1", "win": "w1", "pos": 1, "site": "youtube", "title": "Pasta in ten minutes"},
        {"id": "t2", "win": "w1", "pos": 2, "site": "gmail", "title": "Inbox (3)"},
        {"id": "t3", "win": "w1", "pos": 3, "site": "youtube", "title": "Lo-fi beats",
         "showing": True}],
    "pages": {"t3": "Lo-fi beats\n1.2M views", "w2": "Rent 20,000\nTotal 45,500"},
    "elements": {"t3": [{"id": "e1", "label": "Subscribe"}, {"id": "e2", "label": "Next video"}]},
    "files": [{"path": "C:\\Users\\me\\Downloads\\film.mp4", "size": 900, "days": 3},
              {"path": "C:\\Users\\me\\Downloads\\notes.txt", "size": 1, "days": 0}],
    "playing": {"where": "YouTube", "title": "Lo-fi beats"}, "volume": 40}


if __name__ == "__main__":
    print(make(EXAMPLE)[0].snapshot().text())
