"""Jarvis's small box and its dots never stand on the text box that is being written in (owner, 23 Dec 2026: "The
three dots that appear while typing come directly on top of the box that is typing stuff").

`clear_of` is the rule, pure. `TextBox` finds the box: only its place on the screen is read, never what stands in it.
It asks Windows on a thread of its own, because that may take long, and only while the overlay shows."""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger("jarvis")
EVERY_S = 0.35
STALE_S = 2.0                  # an answer older than this is forgotten: Windows hangs, or the box is gone
TALL = 0.45                    # a text field that fills this much of the screen (a document) can't be stepped off


def clear_of(x: int, y: int, w: int, h: int, box, area, gap: int) -> tuple[int, int]:
    """Where a w x h thing that wants to stand at x, y goes: just above `box` when it would cover it, else just
    below, else where it wanted. box, area: left, top, right, bottom."""
    if not box:
        return x, y
    left, top, right, bottom = box
    if right <= left or bottom <= top or bottom - top > TALL * (area[3] - area[1]) or \
            x >= right + gap or x + w <= left - gap or y >= bottom + gap or y + h <= top - gap:
        return x, y
    for there in (top - gap - h, bottom + gap):
        if area[1] <= there and there + h <= area[3]:
            return x, there
    return x, y


def _find():
    """The place of the text box with the cursor, or None."""
    import uiautomation as auto
    c = auto.GetFocusedControl()
    if c is None:
        return None
    if c.ControlTypeName not in ("EditControl", "ComboBoxControl") and not (
            c.GetPropertyValue(30043) and c.GetPropertyValue(30046) is False):      # it takes a value, isn't read-only
        return None
    r = c.BoundingRectangle
    return int(r.left), int(r.top), int(r.right), int(r.bottom)


class TextBox:
    every = EVERY_S             # longer while only control mode's small logo is up

    def __init__(self, find=_find, clock=time.monotonic):
        self._find, self.clock = find, clock
        self._got = (None, -STALE_S)
        self._on, self._thread, self._failed = threading.Event(), None, False

    def watch(self, on: bool) -> None:
        if not on:
            self._on.clear()
            self._got = (None, -STALE_S)
        elif not self._on.is_set():
            self._on.set()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="keep-off", daemon=True)
                self._thread.start()

    def rect(self):
        box, at = self._got
        return box if self.clock() - at < STALE_S else None

    def look(self) -> None:
        try:
            box = self._find()
        except Exception as e:                       # the control went away meanwhile
            box = None
            if not self._failed:
                self._failed = True
                log.info("overlay: the text box can't be found (%s)", type(e).__name__)
        if self._on.is_set():
            self._got = (box, self.clock())

    def _run(self) -> None:
        try:
            import uiautomation as auto
            keep = auto.UIAutomationInitializerInThread(debug=False)     # noqa: F841  (COM lives as long as this)
        except Exception:
            log.warning("overlay: no way to find the text box", exc_info=True)
            return
        while True:
            self._on.wait()
            self.look()
            time.sleep(self.every)
