"""Which thing on the screen does he mean? The one place that turns "the second one", "the one left of
Paradise PD" or "play Dark" into an item in front of him. Pure: no Windows, no network, no model.

A position ("the third one", "on this list") is never a search. Two items that fit equally are never
guessed between: pick() returns both and he is asked, with numbers on them.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Item:
    """One thing on the screen, from control_see.See.scene (or read off the picture: source "ocr")."""
    id: str
    name: str
    role: str
    rect: tuple                            # left, top, right, bottom, in screen pixels
    zone: str = ""                         # "main", "menu", "dialog", "ad", "" = the page
    row: str = ""                          # the text of the row or card it stands in
    href: str = ""                         # where a link goes: two tiles with one name differ here
    help: str = ""
    off: bool = False                      # outside the visible part
    enabled: bool = True
    source: str = "uia"


@dataclass
class Scene:
    """What is in front of him now. complete: False when the reading ran out of time."""
    hwnd: int
    url: str = ""
    title: str = ""
    view: tuple = (0, 0, 0, 0)
    items: list = field(default_factory=list)
    complete: bool = True
    shut: str = ""                         # why this page may not be read; then items is empty


# ---- his words -------------------------------------------------------------------------------------

# ---- what is in front of him ------------------------------------------------------------------------

# ---- his name for it on theirs ------------------------------------------------------------------------

# ---- his words on what is in front of him -------------------------------------------------------------
