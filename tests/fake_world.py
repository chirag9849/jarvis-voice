"""A made-up PC for the tests of control mode's conversation (part B; every part uses it).

    world, pc = fake_world.make(SCENE_WORLD)

- `pc`     FakePC: the PC itself, plain data: pc.windows, pc.tabs, pc.playing, pc.volume,
           pc.timers_list, pc.typed, pc.clicked, pc.searched, pc.files, and pc.log (every
           thing that was really done, in order).
- `world`  the REAL control_world.World working on that PC: its rules are what is tested.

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

import os
import re
import threading
from datetime import datetime

from jarvis import control_world as cw, files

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
    if ai := next((n for n, u in control_ask.NEW.items() if value == u or n == str(value).lower()), ""):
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
        return f"Reminder set: {text}, {when:%d %b at %H:%M}."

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
        w = self._win(w) or w                    # as it is now, like the real one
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

    def media(self, do: str, what: str, seconds, keys=None) -> str:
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
        exts = {"document": files.DOCS, "video": files.VIDEO, "audio": files.AUDIO}
        hits = []
        for f in self.files:
            path = f["path"]
            is_dir = self.is_folder(path)
            if folder and _key(folder).removesuffix(" folder") not in _key(path) and \
                    ("/" in path or "\\" in path):
                continue
            if kind == "folder" and not is_dir or kind not in ("any", "folder") and is_dir or \
                    kind in exts and os.path.splitext(path)[1].lower() not in exts[kind]:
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


def seed(ids, key: tuple, id_: str) -> None:
    """An id decided by the scene."""
    ids._by_key[key] = id_
    m = re.fullmatch(r"([a-z])(\d+)", id_)
    if m and m[1] in ids._next:
        ids._next[m[1]] = max(ids._next[m[1]], int(m[2]))


class FakeWorld(cw.World):
    """The real World on a FakePC; the scene's own ids stay."""

    def __init__(self, scene: dict | None = None, pc: FakePC | None = None):
        super().__init__(pc=pc or FakePC(scene))
        for w in self.pc.windows:
            seed(self._ids, ("w", w.hwnd, w.pid), w.id)
        for t in self.pc.tabs:
            seed(self._ids, ("t", t.hwnd, tuple(t.rid)), t.id)
        self.pc.ids = self._ids
        self.pc.world = self


def make(scene_world: dict | None = None):
    """(world, pc) for a scene's "world"."""
    world = FakeWorld(scene_world)
    return world, world.pc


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
