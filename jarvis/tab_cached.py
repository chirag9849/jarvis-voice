"""Brave's tab strip in one cached UI Automation call, tried against today's read before it is ever used.
One rule: it replaces today's read only when a trial in this session gave the very same rows and was faster.
Off unless `[control_mode] cached_tabs = true`: the call itself has not run on a real PC yet."""
from __future__ import annotations

import logging
import time

log = logging.getLogger("jarvis.tab_cached")

PROPS = (30000, 30003, 30005)        # RuntimeId, ControlType, Name
TAB_ITEM, CHILDREN = 50019, 2
SAME = ("hwnd", "name", "title", "site", "audible", "showing", "place", "rid")


def read(hwnds: list[int]) -> list[dict]:
    """The rows livestate._World.read_tabs gives, on the reader thread."""
    import uiautomation as auto

    from . import browser, sites
    ia = auto.uiautomation._AutomationClient.instance().IUIAutomation
    request = ia.CreateCacheRequest()
    for p in PROPS:
        request.AddProperty(p)
    only = ia.CreatePropertyCondition(30003, TAB_ITEM)
    out = []
    for h in hwnds:
        win = auto.ControlFromHandle(h)
        found = browser._find_tab_strip(win) if win is not None else None
        if not found:
            raise LookupError("no tab strip")
        showing = sites.clean(win.Name or "")
        all_ = found[0].Element.FindAllBuildCache(CHILDREN, only, request)
        for i in range(all_.Length):
            e = all_.GetElement(i)
            name = e.CachedName or ""
            title = sites.clean(name)
            out.append({"hwnd": h, "name": name, "title": title, "site": sites.of_title(name),
                        "audible": sites.audible(name), "showing": bool(title) and title == showing,
                        "place": i + 1, "rid": tuple(int(x) for x in e.GetCachedPropertyValue(30000) or ()) or None})
    return out


def trial(world, hwnds: list[int], fast=read, clock=time.perf_counter) -> list[dict]:
    """Today's read and the cached one, once. -> today's rows. world.fast is set only when both agree on every
    row and the cached one took less time."""
    t0 = clock()
    rows = world.read_tabs(hwnds)
    t1 = clock()
    try:
        got = fast(hwnds)
        t2 = clock()
    except Exception as e:
        log.info(f"tab read: cached=0 today_ms={(t1 - t0) * 1000:.0f} failed={type(e).__name__}")
        return rows
    same = bool(rows) and [[r[k] for k in SAME] for r in rows] == [[r[k] for k in SAME] for r in got]
    use = same and t2 - t1 < t1 - t0
    if use:
        world.fast = fast
    log.info(f"tab read: cached={int(use)} same={int(same)} tabs={len(rows)}/{len(got)} "
             f"today_ms={(t1 - t0) * 1000:.0f} cached_ms={(t2 - t1) * 1000:.0f}")
    return rows
