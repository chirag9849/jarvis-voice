"""How long one read of Brave's tabs takes on this PC, today's way and in one cached UI Automation call.

    .venv\\Scripts\\python scripts\\tab_read_time.py [--rounds 5]     on the PC, with the owner's OK
    python3 scripts/tab_read_time.py --dry                          anywhere, on made-up numbers

Read only: it lists Brave's windows and reads their tab strips. Nothing is clicked, typed, focused, changed or sent.
It prints numbers only (windows, tabs, milliseconds), never a title, an address or a name."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TABS_S = 0.4                                      # control_pc.TABS_S: what one look waits
# UI Automation: RuntimeId, ControlType, Name, SelectionItem.IsSelected; TabItem; children
PROPS, TAB_ITEM, CHILDREN = (30000, 30003, 30005, 30079), 50019, 2


def timed(read, rounds: int, clock=time.perf_counter) -> tuple[int, list[float]]:
    """(tabs the last round saw, milliseconds of each round)."""
    times, n = [], 0
    for _ in range(rounds):
        t0 = clock()
        n = read()
        times.append((clock() - t0) * 1000)
    return n, times


def line(what: str, got: tuple[int, list[float]]) -> str:
    n, times = got
    mid = sorted(times)[len(times) // 2]
    return (f"{what}: tabs={n} first_ms={times[0]:.0f} median_ms={mid:.0f} worst_ms={max(times):.0f} "
            f"over_budget={sum(t > TABS_S * 1000 for t in times)}/{len(times)}")


def ways():
    """(windows, today's read, the cached read), each read -> number of tabs."""
    import comtypes
    import uiautomation as auto

    from jarvis import browser, whichbrowser
    comtypes.CoInitialize()
    wins = browser.app_windows(whichbrowser.exe())

    def today() -> int:
        tabs = browser.brave_tabs(wins=wins)
        for t in tabs:
            browser._rid(t["tab"])
        return len(tabs)

    ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
    request = ia.CreateCacheRequest()
    for p in PROPS:
        request.AddProperty(p)
    only_tabs = ia.CreatePropertyCondition(30003, TAB_ITEM)
    strips = [found[0].Element for found in map(browser._find_tab_strip, wins) if found]

    def cached() -> int:
        n = 0
        for strip in strips:
            all_ = strip.FindAllBuildCache(CHILDREN, only_tabs, request)
            for i in range(all_.Length):
                e = all_.GetElement(i)
                for p in PROPS:
                    e.GetCachedPropertyValue(p)
                n += 1
        return n

    return (len(wins), len(strips)), today, cached


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args(argv)
    rounds = max(1, args.rounds)
    try:
        counts, today, cached = ((1, 1), lambda: 300, lambda: 300) if args.dry else ways()
        print(f"windows={counts[0]} strips_found={counts[1]}")
        print(line("today", timed(today, rounds)))
        print(line("cached", timed(cached, rounds)))
    except Exception as e:                        # its kind only: a message can hold a title
        print(f"not measured: {type(e).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
