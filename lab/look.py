"""observe(): what the PC shows now, as short text. Rows from top to bottom as on the screen, headings between them."""
from __future__ import annotations

import functools
import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit

from jarvis import agent, control, control_ask, control_kinds, control_see
from jarvis.control_parts import Done, Said
from jarvis.control_see import Node, _controls, _in_order, _on_screen, place_of
from lab import gate

PAGE_MAX, FAR_MAX = 4500, 25          # characters of the page, controls further down
BARE = re.compile(r"\W*(play|watch|watch now|resume|more info|info|details|episodes.*)\W*", re.I)          # says what it does, not to what
CLOCK = re.compile(r"\b\d+(?::\d\d)+\b")
AI = {agent.page_host(url): control_ask.NAMES[k] for k, url in control_ask.NEW.items()}
ADVERT = re.compile(r"\W*(ads?|advertisements?|sponsored( results?| links?)?|promoted|विज्ञापन|प्रायोजित)\W*", re.I)


def _short(text: str, n: int) -> str:
    return control_see._short(text, n).replace('"', "'")          # a name can't end its own quotes and go on as one of our lines


def _all(n) -> list:
    return [n, *(m for k in n.kids for m in _all(k))]


def same(a: str, b: str) -> bool:
    """Two looks at a page that stands still: only a player's clock ran on, and buttons that it draws anew have other numbers. Not when 10:30 PM became 7:00 PM."""
    times = [[functools.reduce(lambda s, x: s * 60 + int(x), t.split(":"), 0) for t in CLOCK.findall(x)] for x in (a, b)]
    bare = [CLOCK.sub("0:00", re.sub(r"\be\d+(?= )", "", x)) for x in (a, b)]
    return bare[0] == bare[1] and all(abs(x - y) <= 5 for x, y in zip(*times))


class Eyes:
    def __init__(self, see, world, desk):
        self.see, self.world, self.desk, self.kinds, self.lines, self.tab, self.few, self.hides, self.url, self.long = see, world, desk, (), [], None, False, False, "", None
        self.woke = ("", 0.0)                            # the page whose buttons were brought up last, and when
        self.alt = ""                                    # the second hearing of his words: "don't read this" counts from either
        self.chats: set = set()                          # ids of the rows in a list of chats
        self.sent = ""                                   # what a send in a chat should have taken out of the writing box (agent.py)
        self.over, self.hide = "", str                   # the heading over the box he writes in (whose chat it is); what takes secrets out of a text

    def page(self, said: str) -> list[str]:
        """The window in front, line by line. What a private page may show is jarvis's own rule (control_see.closed)."""
        see, ask = self.see, self.see._ask_of(Said(said, alt=self.alt), None)
        for limit in (5.0,) if self.long == self.url else (1.0, 5.0):
            began = time.monotonic()
            snap = see._snap(None, limit, ask, order=("menu", "off", "ad"))
            if time.monotonic() - began < limit:
                break
            self.long = self.url                         # a very long page: cut off, what he looks at may be missing
        front = ask.snap
        win = see.screen.front()
        self.kinds = (*(front.kinds if front is not None else ()), *(("terminal",) if win is not None and control_kinds.terminal(win.exe) else ()),
                      *(("files",) if win is not None and win.exe.lower() == "explorer.exe" else ()), *(("AI chat",) if (ai := AI.get(agent.page_host(self.url), "")) else ()))
        if isinstance(snap, Done):
            return [f"(not read: {snap.text})"]
        blank: list = []
        self.hide = snap.hide
        tree = Node("doc", kids=[snap.root, *snap.extra])
        nodes = _controls(tree, blank)
        boxes = {n.called for n in nodes if n.role != "text"}
        nodes = [n for n in nodes if n.role != "text" or n.called not in boxes]          # a label only names the box beside it
        known, marks = {id(n) for n in nodes}, set()

        def rows_in(n) -> None:                          # a row of a table that opens with a click but has no control saying so (a mail or file list)
            kids = [m for m in _all(n) if m is not n]
            if n.role in ("row", "cell") and any(k.role == "cell" for k in kids) and not any(k.role in ("link", "button") for k in kids):
                nodes.extend([k for k in kids if k.role == "cell" and re.search(r"\w", k.called) and all(m.role != "tick" for m in _all(k))][:1])
                marks.update(id(k) for k in kids if k.role == "tick")
            else:
                for k in n.kids:
                    rows_in(k)
        rows_in(tree)
        first = {id(n) for n in nodes} - known
        nodes += [snap.focus] if snap.focus is not None else []      # an editor's own page (Notepad, Word): typed in as a box
        nodes = _in_order([*nodes, *see._by_picture(snap, nodes, blank)], snap.view)[0]
        see.version += 1
        els = {id(n): see._id(n, snap, place_of(n.rect, snap.view, n.off)) for n in nodes}
        self.chats = {els[id(n)].id for box in _all(tree) if box.role in ("list", "table", "tree") and re.search(r"\bchats?(?: list)?\W*$|\bconversations\b|चैट", box.name, re.I)
                      for n in _all(box) if n.role == "listitem" and id(n) in els and not els[id(n)].popup}       # gate.py judges every other list item in a chat app
        head, heads, texts, ads, titles, named = "", {}, [], set(), set(), {}
        for n in nodes:
            named.setdefault(n.called.lower(), []).append(n.tile or n.rect)

        def own(n) -> bool:                              # the words of a control standing here, not of one elsewhere on the page
            return any(l - 40 < n.rect[0] < r + 40 and t - 60 < n.rect[1] < b + 60 for l, t, r, b in named.get(n.called.lower(), ()))
        film = lambda n: path if re.search(r"\d", path := urlsplit(n.href).path) else ""
        films = {film(n): n.called for n in nodes if film(n) and not BARE.fullmatch(n.called)}

        def walk(n, inside: bool, ad: bool, titled: bool) -> None:
            nonlocal head
            was, ad = head, ad or n.zone == "ad" or n.role != "text" and bool(ADVERT.fullmatch(n.called))
            if ad:
                ads.add(id(n))
            if titled or n.role == "heading":
                titles.add(id(n))
            title = n.role == "heading" and own(n)          # a tile's own title is no heading over others
            if n.role == "heading" and n.called and not title:
                head = n.called
            heads[id(n)] = head
            if n.role in ("heading", "text") and n.called and not (inside and n.role == "text") and _on_screen(n, snap.view) and \
                    not title and not own(n):
                texts.append(n)
            for k in list(n.kids):
                walk(k, inside or id(n) in els, ad, titled or n.role == "heading")
            if n.role in ("group", "pane") and n.called:         # a heading in a named part says nothing about what comes after it
                head = was
        walk(tree, False, False, False)
        for t in texts:
            if ADVERT.fullmatch(t.called):               # "Sponsored" in a tile: the nearest control over or under it, starting at the same place
                near = [n for n in nodes if abs(n.rect[0] - t.rect[0]) < 12 and abs(n.rect[1] - t.rect[1]) < 60]
                ads.update(id(n) for n in sorted(near, key=lambda n: abs(n.rect[1] - t.rect[1]))[:1])
        here = [n for n in nodes if _on_screen(n, snap.view)]
        self.over = ai or next((snap.hide(heads.get(id(n), "")) for n in reversed(here) if n.role == "box" and not gate.SEARCH.search(n.called)), "")
        self.few = len(here) < 5
        far = [n for n in nodes if not _on_screen(n, snap.view)]
        side = [n for n in far if snap.view and n.rect[2] > n.rect[0] >= snap.view[2] - 2]           # the rest of a row, or a column a narrow window cuts off
        aside = {id(n) for n in side}
        below, above = ([n for n in far if id(n) not in aside and place_of(n.rect, snap.view) == f"{w} the screen"] for w in ("below", "above"))
        same: dict = {}
        for n in [*here, *below, *side]:                  # the third tile under its heading is "no.3"
            r = n.tile or n.rect
            if n.zone != "menu" and id(n) not in ads and n.role not in ("tick", "button", "box"):    # none of these is ever "the third one"
                lists, tall = same.setdefault((heads.get(id(n)), n.role, id(n) in titles), []), r[3] - r[1]
                fits = next((g for t, g in lists if id(n) in titles or abs(t - tall) <= t / 4), None)          # a longer title takes two lines; anything else that tall is another list
                if fits is None:
                    lists.append((tall, fits := []))
                fits.append(n)
        no: dict = {}
        for g in (g for lists in same.values() for _, g in lists):
            tops = sorted({round((n.tile or n.rect)[1] / 20) for n in g})
            grid = 1 < len(tops) < len(g)
            for i, n in enumerate(g if len(g) > 1 else (), 1):
                top = round((n.tile or n.rect)[1] / 20)
                left = sum(round((m.tile or m.rect)[1] / 20) == top and (m.tile or m.rect)[0] <= (n.tile or n.rect)[0] for m in g)
                no[id(n)] = f"no.{i}" + (f", row {tops.index(top) + 1} place {left}" if grid else "")
        marks_radio = any(e.ticked for e in els.values() if e.role == "radio")          # a list that marks none of its choices doesn't tell which one holds
        often = {x.lower() for x in (n.called for n in nodes) if sum(m.called == x for m in nodes) > 1}

        def show(n) -> str:
            e = els.get(id(n))
            if e is None:
                return f'"{_short(snap.hide(n.called), 90)}"'
            flags = [f'of "{_short(snap.hide(films[film(n)]), 60)}"' if BARE.fullmatch(n.called) and film(n) in films else "", no.get(id(n), ""), "" if e.ticked is None or e.role == "radio" and not marks_radio else "ticked" if e.ticked else "not ticked", "chosen" if e.chosen else "",
                     "open" if e.open else "", "greyed out" if not e.enabled else "", "in a dialog" if e.zone == "dialog" else "", "advert" if id(n) in ads else "",
                     f'contains "{_short(e.value, 60)}"' if e.value and not e.secret else "", f"tip: {_short(e.help, 40)}" if e.help and e.help != e.name else "",
                     f'beside "{_short(e.row, 60)}"' if e.row and (not e.name or e.name.lower() in often) else ""]
            return f'{e.id} {"row" if id(n) in first else e.role} "{"only marks this row" if id(n) in marks else _short(e.name, 90)}"' + "".join(f" ({f})" for f in flags if f)
        out, row = [], []

        def mid(n):
            r = n.tile or n.rect
            return (r[1] + r[3]) / 2
        for n in sorted([*here, *texts], key=mid):
            if row and mid(n) - mid(row[0]) > 12:
                out.append(row)
                row = []
            row.append(n)
        rows = []
        for r in [*out, row]:
            r = sorted(r, key=lambda n: (n.tile or n.rect)[0])
            rows += [f"# {_short(snap.hide(n.called), 80)}" for n in r if n.role == "heading" and id(n) not in els]
            rest = [show(n) for n in r if n.role != "heading" or id(n) in els]
            rows += [" | ".join(rest)] if rest else []
        size = 0
        for i, line in enumerate(rows):
            size += len(line)
            if size > PAGE_MAX:
                rows = [*rows[:i], f"(+{len(rows) - i} more rows: scroll)"]
                break
        for some, title in ((side, "Beside the screen, can be clicked too: "), (below, "Further down, can be clicked too: "), (above, "Further up: ")):
            if some:
                rows.append(title + " | ".join((f"# {_short(snap.hide(h), 60)}: " if (h := heads.get(id(n), "")) != heads.get(id(before), "") else "") + f'{els[id(n)].id} "{_short(els[id(n)].name, 45)}"' + (f" ({no[id(n)].split(',')[0]})" if id(n) in no else "")
                                                for before, n in zip([None, *some], some[:FAR_MAX])) + (f" (+{len(some) - FAR_MAX})" if len(some) > FAR_MAX else ""))
        return rows or ["(nothing to read in this window)"]

    def observe(self, said: str) -> str:
        end = time.monotonic() + 1.5
        while (state := self.world.snapshot(.5)).stale or not state.at or state.slow.volume is None:       # the first read of all takes longest
            if time.monotonic() > end:
                break
            time.sleep(.03)
        self.tab = state.get(state.showing) if state.showing else None
        old, url = self.url, self.world.pc.address(self.tab) if self.tab else ""
        self.url, known = url, self.hides and url == old
        if known:                                        # still the same player: its buttons go again
            self.wake()
        self.lines = self.page(said)
        self.hides = known or bool(url and self.few and self.wake())
        if self.hides and not known:
            self.lines = self.page(said)
        size = lambda w: "minimised" if w.minimized else "full screen" if control._is_full(w.hwnd) else "maximised" if w.side == "full" else "part of the screen"
        sizes = "\nSizes: " + ", ".join(f"{w.id} {size(w)}" for w in state.windows) if state.windows else ""
        return state.text(1800) + sizes + (f"\nIn front: {self.address(url)}" if url else "") + self.mine(url) + "\n---- the window in front, top to bottom ----\n" + "\n".join(self.lines)

    def address(self, url: str) -> str:
        """An address as Claude gets it: what isn't a search in it may be a key or a name; of a page that isn't read, only the site."""
        try:
            u = urlsplit(url if "://" in url else "https://" + url)
        except ValueError:                              # "[abc", half typed in the bar
            return ""
        if self.lines[:1] and self.lines[0].startswith("(not read:"):
            return u.hostname or ""
        asks = urlencode([(k, v) for k, v in parse_qsl(u.query) if k.lower() in gate._ASKS])
        return self.hide(url.split("#")[0].split("?")[0] + (f"?{asks}" if asks else ""))

    @staticmethod
    def mine(url: str) -> str:
        """The profile he saved for this site, for a "Who's watching?" page."""
        from jarvis import profiles
        saved = next((d for site in profiles.SITES if site in url and (d := profiles.STORE.get(site))), None)
        return f"\nHis own profile here: {saved['name'] or 'no.' + str(saved['place'])}" if saved else ""

    def wake(self) -> bool:
        """A player hides its buttons until the mouse moves."""
        win = self.see.screen.front()
        if win is None:
            return False
        if self.woke[0] == self.url and time.monotonic() - self.woke[1] < 1.5:         # they stay for about three seconds
            return True
        l, t, r, b = win.rect
        for d in (0, 9):
            self.desk.move((l + r) // 2 + d, (t + b) // 2 + d)
            time.sleep(.15)
        self.woke = self.url, time.monotonic()
        return True

    def settled(self, said: str, most: float, guess=lambda text: None) -> str:
        """After an act: the first look that comes out the same twice (after a send: with the words gone from the box), or the last one in time.
        guess gets every look that is news, so that Claude can start on it while the next look makes sure."""
        end, old = time.monotonic() + most, None
        sent, self.sent = self.sent, ""
        while True:
            time.sleep(.2)
            self.world.forget()
            new = self.observe(said)
            held = sent and any(f'contains "{_short(self.hide(sent), 60)}"' in line for line in self.lines)
            if not held and (len(self.lines) > 1 or " | " in self.lines[0]):          # one line may be a page that is still empty, or a player's row of buttons
                if old is not None and same(new, old):
                    return new
                guess(new)
            if time.monotonic() > end:
                return new
            old = new
