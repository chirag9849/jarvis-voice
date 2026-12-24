"""Control mode tidies up after itself (owner, 23 Dec 2026: "without overdoing it, it should also have some sort of
cleanup mechanism for things that it is sure is not required again ... I think it will be better if it can do it on its
own"). The rule alone, without Windows: World (control_world.tidy) knows the facts and closes.

Only a tab that Jarvis opened itself, for an older order, and that nobody came back to. Only three kinds: an empty tab,
the page with the results of a search, the start page of an AI chat on which nothing was asked. Never one that shows,
plays, is marked, is private, or holds words that were not sent; never a page he went on in (its title changed).
"""
from __future__ import annotations

from dataclasses import dataclass

EMPTY, RESULTS, START = "empty", "results", "start page"
AWAY_S = {EMPTY: 60.0, START: 180.0, RESULTS: 240.0}      # out of his sight for this long
NEWER = {EMPTY: 1, START: 1, RESULTS: 2}                  # orders since the one it was opened for
AT_ONCE = 5


@dataclass(frozen=True)
class Tab:
    id: str
    kind: str                  # "" : none of the three
    ours: bool = False         # Jarvis opened it in this session and it is still the same page
    away_s: float = 0.0        # since it last showed; 0 while it does
    orders: int = 0            # orders that came after the one it was opened for
    came_back: bool = False    # he, or an order of his, went back to it
    keep: bool = False         # shows, plays, marked, private, or holds unsent words


def done_with(tabs: list[Tab]) -> list[str]:
    """The ids that can go, the longest unseen first."""
    out = [t for t in tabs if t.kind in AWAY_S and t.ours and not t.keep and not t.came_back and
           t.away_s >= AWAY_S[t.kind] and t.orders >= NEWER[t.kind]]
    return [t.id for t in sorted(out, key=lambda t: -t.away_s)[:AT_ONCE]]
