"""Which tab a start of ours made, decided later: with hundreds of tabs no whole read ends while he waits.
One rule: a tab is marked ours only when a whole read begun before the start and the first ones after it prove it
new (World._surely_new), and he did nothing himself meanwhile. Anything unsure: it stays his, for good.
It reads nothing on an order's path: it looks at what the one tab reader has ended, and asks for a read only when
that reader is idle."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace

log = logging.getLogger("jarvis.control_own")

POLL_S = 0.2             # how often the background looks at what the reader has ended
AFTER_S = 1.0            # a read begun this long after the start shows what it made
CLAIM_S = 20.0           # undecided after this: it stays his
BASE_S = 30.0            # the list from before may be this old, if no Brave title changed since


@dataclass
class Claim:
    at: float            # the start, on the PC's clock
    order: str
    fits: object         # tab -> is it what was started?
    windows: list        # the windows before the start
    titles: dict         # ... Brave's: hwnd -> title
    base: list | None    # the tabs before it, when that list was whole


class Owner:
    def __init__(self, world, brave: str):
        self.world, self.brave = world, brave
        self.claims: list[Claim] = []
        self.reads: dict[float, tuple] = {}      # begun at -> (tabs with ids, Brave titles then)
        self._off = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def add(self, at: float, order: str, fits, before) -> None:
        titles = {w.hwnd: w.title for w in before.windows if w.exe == self.brave}
        if not titles or not hasattr(self.world.pc, "last_whole"):
            return                               # Brave has to start: its restored tabs are his
        self._note()                             # the read from before, ahead of any that replaces it
        with self._lock:
            self.claims.append(Claim(at, order, fits, list(before.windows), titles,
                                     list(before.tabs) if before.tabs_ok else None))
        if not getattr(self.world.pc, "sync", False) and (self._thread is None or not self._thread.is_alive()):
            self._off = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._off,), daemon=True,
                                            name="control-world-own")
            self._thread.start()

    def drop(self) -> None:
        """"Terminate", or control mode ends: nothing undecided is ever ours."""
        self._off.set()
        with self._lock:
            self.claims, self.reads = [], {}

    def _run(self, off: threading.Event) -> None:
        while self.claims and not off.wait(POLL_S):
            try:
                self.settle()
            except Exception as e:
                log.info("control own: given up (%s)", type(e).__name__)
                self.drop()

    def _note(self) -> None:
        got = self.world.pc.last_whole()
        if got is None:
            return
        made, tabs, titles = got
        if any(abs(made - m) < 0.001 for m in self.reads):
            return
        tabs = [replace(t) for t in tabs if t.rid is not None]
        with self.world._lock:
            self.world._ids.tabs(tabs)
        self.reads[made] = (tabs, titles)
        for m in sorted(self.reads)[:-6]:
            del self.reads[m]

    def settle(self) -> None:
        self._note()
        now = self.world.pc.clock()
        for c in list(self.claims):
            if self._off.is_set():
                return
            used = self.world.pc.last_input()
            his = used is None or used[0] > c.at and not used[1]
            if c.base is None:                   # the newest whole read begun before the start, nothing changed since
                c.base = next((self.reads[m][0] for m in sorted(self.reads, reverse=True)
                               if c.at - BASE_S <= m < c.at and self.reads[m][1] == c.titles), None)
            after = [self.reads[m][0] for m in sorted(self.reads) if m >= c.at + AFTER_S]
            if not his and now - c.at <= CLAIM_S and not after:
                self.world.pc.ask_whole()        # starts one only when the reader is idle
                continue
            if not his and c.base is not None and after:
                self._decide(c, after[0])
            with self._lock:
                if c in self.claims:
                    self.claims.remove(c)

    def _decide(self, c: Claim, tabs: list) -> None:
        from .control_world import State
        ids = {w.hwnd: w.id for w in c.windows}
        def state(mine):
            return State(windows=c.windows, tabs=[replace(t, window=ids[t.hwnd]) for t in mine if t.hwnd in ids])
        before, after = state(c.base), state(tabs)
        had = {t.id for t in before.tabs}
        new = self.world._surely_new(before, after, [t.id for t in after.tabs if t.id not in had])
        hit = [t for t in after.tabs if t.id in new and c.fits(t)]
        if len(hit) != 1:
            log.info("control own: not marked, candidates=%d fitting=%d", len(new), len(hit))
            return
        with self._lock, self.world._lock:
            if c not in self.claims:
                return                           # "terminate" came meanwhile
            self.world._opened[hit[0].id] = hit[0].site_name
            self.world._for[hit[0].id] = c.order
        log.info("control own: one tab marked as ours after %.1f s", self.world.pc.clock() - c.at)
