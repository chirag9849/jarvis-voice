"""The agent cleans up after its own order (owner, 29 Dec 2026), by code: no Claude call, only what it did itself,
and when it can't tell, things stay as they are."""
from __future__ import annotations

import logging
import re
import time

from jarvis import sites

log = logging.getLogger("jarvis")
NEW = re.compile(r"\b(new|another|naya|nayi|nai|dusra|doosra|ek aur)\b", re.I)
RESULTS = re.compile(r"[?&](q|k|query|search_query)=|/search\b|/results\b", re.I)
BLANK = re.compile(r"(new tab|about:blank)?$", re.I)


def bare(url: str) -> str:
    return re.sub(r"^www\.", "", re.sub(r"^\w+://", "", url.split("#")[0])).rstrip("/")


def _words(text: str) -> set:
    return set(re.findall(r"[^\W_]{2,}", text.lower()))


def _quiet(fn):
    """Tidying never spoils an order."""
    def go(*a):
        try:
            return fn(*a)
        except Exception:
            log.info("lab: tidying: %s failed", fn.__name__, exc_info=True)
            return ""
    return go


def clear(desk, ref) -> bool:
    """Empties a box by keys. False: it didn't get the keyboard, so nothing was pressed."""
    desk.do(ref, "focus")
    time.sleep(.05)
    if not desk.has_focus(ref):                              # the keys would go elsewhere
        return False
    desk.press(["ctrl"], "a")
    desk.press([], "delete")
    time.sleep(.05)
    return True


class Tidy:
    def __init__(self, agent):
        self.a, self.mine, self.seen = agent, set(), {}      # search words it typed; tab id -> address last seen there
        self.urls, self.typings = {}, []                     # this order, for "try again": tab id -> [first, last address]; (box, what stood in it)
        self.boxes, self.openers, self.before, self.through, self.wrote = [], [], None, set(), set()

    def _tabs(self):
        return self.a.world.snapshot(.3).tabs

    def _saw(self) -> str:
        """The id of the tab in front."""
        tab = self.a.eyes.tab
        if tab is not None and self.a.eyes.url:
            self.seen[tab.id] = self.a.eyes.url
        return tab.id if tab is not None else ""

    # ---- during the order

    @_quiet
    def start(self) -> None:
        self.boxes, self.openers, self.through, self.wrote, self.before = [], [], set(), set(), None
        self.urls, self.typings = {}, []
        self.before = {t.id for t in self._tabs()}

    @_quiet
    def typed(self, ref, text: str, was: str, search: bool) -> None:
        self.typings.append((ref, was))
        tab = self._saw()
        if not search:
            self.wrote.add(tab)                              # words that may not be sent: this tab is never closed
        elif not was.strip() or was.strip() in self.mine:    # a box that held his words stays his
            self.mine.add(text.strip())
            self.boxes = [b for b in self.boxes if b["ref"] != ref]
            self.boxes.append({"ref": ref, "text": text, "tab": tab, "url": self.a.eyes.url, "window": self.a.desk.foreground(), "over": self.a.eyes.over, "name": set(), "stays": False})

    @_quiet
    def pressed(self, el, ref) -> None:
        tab = self._saw()
        self.through.add(tab)
        for b in self.boxes:
            if tab != b["tab"] or self.a.eyes.url != b["url"]:
                b["stays"] = True                            # a results page with its own address
            elif _words(el.name) & _words(b["text"]):
                b["name"] |= _words(el.name)                 # what was searched for was pressed
        for o in self.openers:
            o["left"] = o["left"] or el.id in o["had"]       # something that was there without the menu
        now = self.a.desk.live(ref)
        if now is not None and now.opened is False:
            self.openers.append({"ref": ref, "had": set(re.findall(r"\be\d+\b", "\n".join(self.a.eyes.lines))) - {el.id}, "left": False})

    @_quiet
    def go_to(self, url: str) -> str:
        """This address is open already: that tab comes to the front. "": it isn't, or he asked for a new one."""
        if NEW.search(self.a.heard):
            return ""
        self._saw()
        want, part = bare(url), url.partition("#")[2]            # Gmail's inbox and drafts differ only after the #
        site = not part and "/" not in want and "?" not in want and sites.of_url(url)     # a site's front page: any tab of it does
        for t in self._tabs():
            if not t.private and (bare(at := self.seen.get(t.id, "")) == want and part in ("", at.partition("#")[2]) or site and t.site == site):
                if not t.showing and self.a.pc.show_tab(t):
                    return ""
                return "It was open already; it is in front now."
        return ""

    # ---- at the end

    def end(self) -> None:
        began = time.monotonic()
        for step in (Tidy._boxes, Tidy._menus, Tidy._close):
            self.a._halt()                                   # the stop word ends it: Stopped gets past _quiet
            _quiet(step)(self)
        self.a.stat["tidy"] = round(time.monotonic() - began, 2)

    def _open(self, b: dict) -> bool:
        """Is what was searched for SEEN open on the last screen? A press alone isn't: the first one can be lost."""
        typed, eyes = _words(b["text"]), self.a.eyes
        if typed and typed <= _words(eyes.over):             # its heading over the box he writes in: pressed, or Enter brought it up
            return bool(b["name"]) or eyes.over != b["over"] and eyes.url == b["url"]
        return any((head := _words(line[2:])) and head <= b["name"] and head & typed for line in eyes.lines if line.startswith("# "))

    def _boxes(self) -> None:
        desk = self.a.desk
        for b in self.boxes:
            now = desk.live(b["ref"]) if not b["stays"] and self._open(b) else None
            if now is None or (now.value or "").strip() != b["text"].strip() or desk.foreground() != b["window"] or self._saw() != b["tab"]:
                continue
            was = desk.focused_ref()
            if not clear(desk, b["ref"]):
                continue
            if (left := desk.live(b["ref"])) is not None and (left.value or "").strip():
                log.info("lab: the search box kept its words")
            if was is not None:
                desk.do(was, "focus")

    def _menus(self) -> None:
        for o in self.openers:
            now = self.a.desk.live(o["ref"]) if o["left"] else None
            if now is not None and now.opened:
                self.a.desk.do(o["ref"], "shut")

    def _close(self) -> None:
        """Tabs that were only the way there, and an older copy of the page now in front; then jarvis's own rule
        for old leftovers (control_tidy), which also needs to know what was opened here."""
        world, front = self.a.world, self._saw()
        tabs = self._tabs()
        here = next((t for t in tabs if t.showing and t.id == front), None)
        new = [t for t in tabs if self.before is not None and t.id not in self.before and t.id not in world._his_hand]
        for t in new:
            world._opened[t.id], world._for[t.id] = t.site_name, self.a.heard
            if RESULTS.search(self.seen.get(t.id, "")):
                world._found[t.id] = t.title
        world._orders = [*world._orders, self.a.heard][-60:]
        url = bare(self.seen.get(front, ""))
        for t in tabs:
            self.a._halt()
            if here is None or BLANK.match(here.title or "") or t is here or t.showing or t.playing or t.private or t.id in self.wrote or t.id in world._his_hand:
                continue
            way = t in new and (BLANK.match(t.title or "") or t.id in self.through and RESULTS.search(self.seen.get(t.id, "")))
            double = url and here in new and t not in new and t.id in world._opened and bare(self.seen.get(t.id, "")) == url
            if way or double:
                world._closing[t.id] = ""                    # closed by jarvis, not by him
                if not self.a.pc.close_quiet(t):
                    world._closing.pop(t.id, None)
        world.tidy_soon()
