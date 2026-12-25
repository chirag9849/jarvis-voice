"""Click by numbers: numbered tags on the clickable things of the window in front.

Owner item 6 (2026-11-20). "Show numbers" (also "show labels", "number the buttons",
"label this") puts small numbered tags on the buttons, links, boxes, list rows, tabs and
check boxes of the window in front, like Windows Voice Access, on whichever of his three
screens that window is. Then "click 7", "click number 12", "open the third link",
"click the text box", "click Play" (a tag's name), "hide numbers". The tags go away on
"hide numbers", after a click, when the window in front changes or moves, or after
about 60 s.

Where the targets come from (free, local, CPU only: rule 54, no Claude):
  - UI Automation: the window's control tree, read in ONE cached call
    (FindAllBuildCache) for the clickable control types; visible, on screen, enabled.
  - Windows OCR (Windows.Media.Ocr through jarvis/ocr.ps1, a PowerShell helper that
    stays open like jarvis/media_sessions.ps1): Brave hides page contents from
    accessibility, so on a browser page (or an app with almost nothing in its tree) the
    words on screen become targets, grouped into lines and split where a line has wide
    gaps (a row of menu items). Capture: jarvis.eyes.capture of the window (BitBlt), a
    gray picture sent over a pipe; nothing is saved to disk. The tags' own window is
    left out of captures.
  UIA and OCR targets that cover the same spot are merged (UIA wins, OCR lends its words
  to a nameless button). Numbers follow reading order: rows top to bottom, then left to
  right, so the same screen always gets the same numbers.

Clicks: a real left click (SendInput, jarvis.agent.Desktop.click) at the target's
center, only if the same window is still in front, it hasn't moved, and the target is
still where it was (UIA: its rectangle; OCR: the picture under it); the cursor goes back
after. Safety tiers (a design rule), the screen agent's own checks (jarvis.agent):
  - hard tier, refused (shown red, `Restricted`): payment / account / security pages,
    system tools (`agent.classify` "blocked"), controls that delete / buy / send / post
    / comment / sign out... (`agent.risky_label`), programs and installers
    (`agent.EXEC_RE`), password / card / comment boxes (`SECRET_FIELD`, `PUBLIC_FIELD`);
  - mail and chats: tags may show, clicks are refused (look only, like the screen
    agent: a click in a chat could open, call or send);
  - easier tier (like, subscribe, follow, save, watch later, sign in, accept cookies,
    closing a tab, a Settings change, any click on a sign-in page): `tools.Confirm`
    ("Click 'Like' on YouTube? Say 'allowed, allowed'."), bound to that window, page and
    control: resume() checks all three again before it clicks.
"Click the text box" only puts the cursor there: typing is not part of this.
"""
from __future__ import annotations

import contextlib
import json
import logging
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

log = logging.getLogger("jarvis")

ACTIONS = frozenset({"labels"})
SCRIPT = Path(__file__).with_name("ocr.ps1")

DEFAULTS = {
    "timeout_s": 60.0,        # tags go away after this long
    "watch_s": 0.4,           # how often the watcher checks the window while tags show
    "ocr": "auto",            # "auto" (browsers, or apps with few controls), "always", "off"
    "ocr_min_uia": 8,         # "auto": OCR an app when UIA finds fewer targets than this
    "ocr_upscale": 1.0,       # picture scale for OCR on 100% screens (1.0 = as is)
    "max_labels": 150,        # most tags at once (the rest of a long page is left out)
    "uia_max": 4000,          # most UIA elements read from one window
}

# ---- what a target is ------------------------------------------------------------------------

KIND_OF = {"ButtonControl": "button", "SplitButtonControl": "button",
           "HyperlinkControl": "link", "EditControl": "box", "ComboBoxControl": "box",
           "ListItemControl": "item", "TreeItemControl": "item", "DataItemControl": "item",
           "MenuItemControl": "menu", "TabItemControl": "tab",
           "CheckBoxControl": "check", "RadioButtonControl": "check"}
OCR_CTRL = "OcrText"
MIN_SIDE = 6                  # px: smaller is not something to click
CONTAINER_SHARE = 0.6         # a "control" covering 60%+ of the window is a container


@dataclass
class Target:
    name: str
    kind: str                         # button link box item menu tab check text
    ctrl: str                         # UIA control type name, or "OcrText"
    rect: tuple[int, int, int, int]   # physical screen pixels (left, top, right, bottom)
    source: str = "uia"               # "uia" | "ocr"
    n: int = 0                        # its number on screen
    aid: str = ""
    cls: str = ""
    password: bool = False
    ref: object = field(default=None, repr=False, compare=False)    # the UIA element
    crop: object = field(default=None, repr=False, compare=False)   # OCR: gray pixels

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2

    @property
    def w(self) -> int:
        return self.rect[2] - self.rect[0]

    @property
    def h(self) -> int:
        return self.rect[3] - self.rect[1]

    def label(self) -> str:
        n = " ".join((self.name or "").split())
        return n if len(n) <= 60 else n[:57].rstrip() + " (cut)"


def _area(r) -> int:
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def _inter(a, b) -> tuple[int, int, int, int]:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _inside(pt, r, pad: int = 0) -> bool:
    return r[0] - pad <= pt[0] < r[2] + pad and r[1] - pad <= pt[1] < r[3] + pad


def from_elements(elems: list[dict], win: tuple[int, int, int, int]) -> list[Target]:
    """Clickable targets from UIA elements (dicts: type, name, rect, offscreen, enabled,
    aid, cls, password, ref). Visible part only; containers and specks dropped."""
    out: list[Target] = []
    seen: dict[tuple, int] = {}
    win_area = max(1, _area(win))
    for e in elems:
        kind = KIND_OF.get(e.get("type") or "")
        if not kind or e.get("offscreen") or e.get("enabled") is False:
            continue
        r = e.get("rect")
        if not r or len(r) != 4:
            continue
        vis = _inter(tuple(int(v) for v in r), win)
        if vis[2] - vis[0] < MIN_SIDE or vis[3] - vis[1] < MIN_SIDE:
            continue
        if _area(vis) >= CONTAINER_SHARE * win_area:
            continue
        t = Target(" ".join(str(e.get("name") or "").split()), kind, e["type"], vis,
                   "uia", aid=str(e.get("aid") or ""), cls=str(e.get("cls") or ""),
                   password=bool(e.get("password")), ref=e.get("ref"))
        same = seen.get(vis)
        if same is not None:
            # One spot, two elements (Explorer's address bar is a combo box AND its
            # edit): one tag. Keep the named one, and a button / box over a list row.
            old = out[same]
            if (t.name and not old.name) or (old.kind == "item" and t.kind != "item") or \
                    (t.password and not old.password):
                out[same] = replace(t, password=t.password or old.password)
            continue
        seen[vis] = len(out)
        out.append(t)
    return out


def ocr_targets(lines: list[dict], region: tuple[int, int, int, int], scale: float = 1.0,
                gray: np.ndarray | None = None) -> list[Target]:
    """Targets from OCR lines ({"t": text, "w": [[word, x, y, w, h], ...]}, pixels of a
    picture of `region` scaled by `scale`). A line splits where the gap between two words
    is wider than the line's word height (a row of separate menu items)."""
    out = []
    s = scale or 1.0
    for line in lines or []:
        words = [w for w in (line.get("w") or []) if len(w) == 5 and str(w[0]).strip()]
        if not words:
            continue
        words.sort(key=lambda w: w[1])
        height = float(np.median([w[4] for w in words])) or 1.0
        groups, cur = [], [words[0]]
        for w in words[1:]:
            prev = cur[-1]
            if w[1] - (prev[1] + prev[3]) > 0.9 * height:
                groups.append(cur)
                cur = [w]
            else:
                cur.append(w)
        groups.append(cur)
        for g in groups:
            text = " ".join(str(w[0]) for w in g)
            if len(re.findall(r"[^\W_]", text)) < 2:
                continue                                   # a stray mark, not a target
            x0 = min(w[1] for w in g)
            y0 = min(w[2] for w in g)
            x1 = max(w[1] + w[3] for w in g)
            y1 = max(w[2] + w[4] for w in g)
            pad = max(1, round(2 * s))
            rx = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
            rect = (region[0] + int(rx[0] / s), region[1] + int(rx[1] / s),
                    region[0] + int(np.ceil(rx[2] / s)), region[1] + int(np.ceil(rx[3] / s)))
            rect = _inter(rect, region)
            if rect[2] - rect[0] < 3 or rect[3] - rect[1] < 3:
                continue
            crop = None
            if gray is not None:
                c = gray[max(0, rect[1] - region[1]):rect[3] - region[1],
                         max(0, rect[0] - region[0]):rect[2] - region[0]]
                crop = c.copy() if c.size else None
            out.append(Target(text, "text", OCR_CTRL, rect, "ocr", crop=crop))
    return out


def merge(uia: list[Target], ocr: list[Target]) -> list[Target]:
    """UIA targets, plus the OCR ones no UIA target already covers. A nameless UIA
    target takes the words OCR read inside it."""
    uia = list(uia)
    kept = []
    for o in ocr:
        covered = None
        for i, u in enumerate(uia):
            if _inside(o.center, u.rect, 2) or _area(_inter(o.rect, u.rect)) > 0.5 * max(
                    1, _area(o.rect)):
                covered = i
                break
        if covered is None:
            kept.append(o)
        elif not uia[covered].name:
            uia[covered] = replace(uia[covered], name=o.name)
    return uia + kept


def reading_order(targets: list[Target]) -> list[Target]:
    """Rows top to bottom (a target joins a row when its top is within half a typical
    target height of the row's first), each row left to right; numbered from 1."""
    if not targets:
        return []
    hs = sorted(max(1, t.h) for t in targets)
    tol = max(4, hs[len(hs) // 2] // 2)
    rows: list[list[Target]] = []
    for t in sorted(targets, key=lambda t: (t.rect[1], t.rect[0])):
        if rows and t.rect[1] - rows[-1][0].rect[1] <= tol:
            rows[-1].append(t)
        else:
            rows.append([t])
    out = []
    for row in rows:
        out.extend(sorted(row, key=lambda t: (t.rect[0], t.rect[1])))
    return [replace(t, n=i + 1) for i, t in enumerate(out)]


# ---- words -> request --------------------------------------------------------------------------

_ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
         "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_HINDI = {"ek": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4, "paanch": 5,
          "panch": 5, "chhe": 6, "chhah": 6, "che": 6, "saat": 7, "sat": 7, "aath": 8,
          "ath": 8, "nau": 9, "das": 10, "gyarah": 11, "gyara": 11, "barah": 12, "bara": 12,
          "terah": 13, "chaudah": 14, "pandrah": 15, "solah": 16, "satrah": 17,
          "atharah": 18, "unnees": 19, "bees": 20}
_NUM_WORD = "|".join(sorted(list(_ONES) + list(_TENS) + list(_HINDI), key=len, reverse=True))
NUM = rf"(?P<num>\d{{1,3}}|(?:{'|'.join(_TENS)})(?:[\s-](?:{'|'.join(k for k, v in _ONES.items() if 1 <= v <= 9)}))?|{_NUM_WORD})"

_ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4,
        "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7,
        "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10, "last": -1,
        "pehla": 1, "pahla": 1, "pehli": 1, "pahli": 1, "dusra": 2, "doosra": 2,
        "dusri": 2, "doosri": 2, "teesra": 3, "tisra": 3, "teesri": 3, "tisri": 3,
        "chautha": 4, "chauthi": 4, "paanchva": 5, "panchva": 5, "paanchvi": 5}
ORD = "(?P<ord>" + "|".join(sorted(_ORD, key=len, reverse=True)) + ")"
_KIND_WORDS = {"link": "link", "links": "link", "result": "link", "search result": "link",
               "button": "button", "box": "box", "text box": "box", "search box": "box",
               "field": "box", "text field": "box", "checkbox": "check", "check box": "check",
               "option": "item", "item": "item", "row": "item"}
KIND = "(?P<kind>" + "|".join(sorted(map(re.escape, _KIND_WORDS), key=len, reverse=True)) + ")"


def parse_number(s: str) -> int | None:
    s = (s or "").strip().lower().replace("-", " ")
    if not s:
        return None
    if s.isdigit():
        return int(s)
    parts = s.split()
    if len(parts) == 1:
        return _ONES.get(s, _TENS.get(s, _HINDI.get(s)))
    if len(parts) == 2 and parts[0] in _TENS and _ONES.get(parts[1], 0) in range(1, 10):
        return _TENS[parts[0]] + _ONES[parts[1]]
    return None


_LEADS = r"(?:(?:now|ok|okay|and|then|just|go ahead and|please)\s+)*"
_ENDS = r"(?:\s+(?:please|jarvis|now|for me|karo|kar do|kardo))*"
_SHOW_WHAT = r"(?:numbers?|labels?|tags?|the numbers?|the labels?|the tags?|number tags?|" \
             r"click numbers?|click labels?)"
_SHOW = [
    rf"(?:show|display|put up|turn on|bring up|give me)(?: me)? {_SHOW_WHAT}"
    rf"(?: on (?:the |this )?(?:screen|page|window|app|buttons?|links?))?",
    r"(?:show|put) (?:the )?numbers on (?:the |this )?(?:screen|page|window|buttons?|links?)",
    r"(?:number|label|tag) (?:the |all the |these |those )?(?:buttons?|links?|"
    r"things|stuff|screen|page|window)",
    r"label (?:this|it|everything)(?: page| window| screen)?",
    r"numbers? on",
    r"(?:numbers?|labels?) (?:dikhao|dikha do|lagao|laga do|chalu karo|on karo)",
    r"show (?:me )?what i can click",
]
_HIDE = [
    rf"(?:hide|close|clear|turn off|switch off|get rid of|stop showing|take away|take off)"
    rf" {_SHOW_WHAT}(?: on (?:the |this )?(?:screen|page|window))?",
    r"numbers? off|labels? off|no (?:more )?numbers",
    # 2026-11-26 19:53 "Remove numbers from screen" went to the screen agent as a delete
    # (refused, red) and "Don't show numbers on screen" was dropped.
    rf"(?:remove|delete|erase|don'?t show|do not show|no need for|stop) (?:the )?"
    rf"{_SHOW_WHAT}(?: (?:from|on|off) (?:the |this )?(?:screen|page|window))?",
    r"(?:numbers?|labels?) (?:hatao|hata do|band karo|band kar do|off karo)",
]
_VERB = r"(?:click|clique|klick|tap|select|choose)"
_CLICK_N = [
    rf"{_VERB}(?: on)?(?: (?:the )?(?:number|no|label|tag|hash))? {NUM}",
    rf"press (?:on )?(?:the )?(?:number|no|label|tag) {NUM}",
    rf"(?:number |no )?{NUM} (?:pe|par|pr|per|on) (?:click|tap)(?: (?:karo|kar do|kardo|"
    rf"karna|kijiye|do))?",
    rf"(?:number|no) {NUM} (?:dabao|daba do|click karo|click)",
]
_OPEN = r"(?:open|click|click on|tap|tap on|select|go to|visit|press|hit)"
_CLICK_ORD = [
    rf"{_OPEN} (?:the )?{ORD} {KIND}(?: (?:on|in) (?:the |this )?(?:page|screen|list|window))?",
    rf"{ORD} {KIND} (?:kholo|khol do|open karo|pe click karo|par click karo|click karo|"
    rf"dabao|daba do)",
]
_BOX = [
    r"(?:click|tap|go|put the cursor) (?:on |in |into |to )?(?:the )?(?P<hint>search|text|"
    r"input|name|url|address)? ?(?P<box>box|field|bar)",
]
_CLICK_NAME = [
    r"(?:click|tap)(?: on)? (?:the )?(?P<name>[\w'&+.-]+(?: [\w'&+.-]+){0,5}?)"
    r"(?: (?:button|link|tab|icon|option))?",
    r"press (?:the )?(?P<name>[\w'&+.-]+(?: [\w'&+.-]+){0,4}?) (?:button|link|icon)",
    r"(?P<name>[\w'&+.-]+(?: [\w'&+.-]+){0,3}?) (?:pe|par) click (?:karo|kar do|kardo)",
]
# Not a request: talk about a click, TV / video lines, "click here", "click it".
_NOT_NAME = re.compile(r"^(?:it|this|that|here|there|them|me|him|her|on|away|again|"
                       r"something|anything|everything|around|the|a|an)$|\b(?:here|below|"
                       r"above|description|bio|down there|in the|the link in|yesterday|"
                       r"(?<!watch )later|tomorrow)\b")
_TRAIL_APP = re.compile(r"\s+(?:on|in) (?:the |this )?(?:youtube|spotify|netflix|brave|"
                        r"browser|page|screen|window|app|website|site)$")

_C = lambda ps: [re.compile(rf"^{_LEADS}(?:{p}){_ENDS}$") for p in ps]  # noqa: E731
_RX_SHOW, _RX_HIDE = _C(_SHOW), _C(_HIDE)
_RX_N, _RX_ORD, _RX_BOX, _RX_NAME = _C(_CLICK_N), _C(_CLICK_ORD), _C(_BOX), _C(_CLICK_NAME)


def _norm(text: str) -> str:
    try:
        from .commands import normalize
        t = normalize(text or "")
    except Exception:
        t = (text or "").lower().strip()
    t = t.replace("#", " number ").replace("'s ", "s ")
    t = " ".join(t.split())
    # normalize() drops a last "now" as filler, but on a button it is part of the name:
    # "click Not now" clicked "not" (2026-11-24 audit). "Skip now", "Watch now" too.
    raw = " ".join(re.sub(r"[^\w#' ]+", " ", (text or "").lower()).split())
    if raw.endswith(" now") and not t.endswith(" now") and re.search(
            r"\b(?:click|tap|press|hit|select)\b", t) and not re.search(r"\d\s*$", t):
        t += " now"
    return t


# "Not now" is a button of its own; the bare word would also match "Not interested"
# (the other "now" buttons, "Play now", "Skip now", keep their plain name: "Play" must
# still find a "Play" button).
_NOW_BUTTONS = {"not"}


def _decide(t: str) -> tuple[str, dict] | None:
    if not t:
        return None
    if any(rx.match(t) for rx in _RX_SHOW):
        return "labels", {"op": "show"}
    if any(rx.match(t) for rx in _RX_HIDE):
        return "labels", {"op": "hide"}
    for rx in _RX_N:
        m = rx.match(t)
        if m:
            n = parse_number(m.group("num"))
            if n and 1 <= n <= 999:
                return "labels", {"op": "click", "n": n, "ordinal_kind": "", "name": ""}
    for rx in _RX_ORD:
        m = rx.match(t)
        if m:
            return "labels", {"op": "click", "n": _ORD[m.group("ord")],
                              "ordinal_kind": _KIND_WORDS[m.group("kind")],
                              "name": "search" if "search" in m.group("kind") else ""}
    for rx in _RX_BOX:
        m = rx.match(t)
        if m:
            hint = m.group("hint") or ""
            if m.group("box") == "bar" and not hint:
                return None                           # "click the bar": which one?
            name = hint if hint in ("search", "name", "url", "address") else ""
            return "labels", {"op": "click", "n": 0, "ordinal_kind": "box", "name": name}
    for rx in _RX_NAME:
        m = rx.match(t)
        if m:
            name = _TRAIL_APP.sub("", m.group("name")).strip()
            if not name or _NOT_NAME.search(name) or parse_number(name) is not None:
                return None
            if t.endswith(" now") and not name.endswith(" now") and \
                    name.split()[-1] in _NOW_BUTTONS:
                name += " now"              # the button is "Not now", not "Not"
            return "labels", {"op": "click", "n": 0, "ordinal_kind": "", "name": name}
    return None


_PRESS_SHOWN = re.compile(rf"^(?:press|hit|push|open|choose|pick|go to)(?: on)? "
                          rf"(?:the )?(?:number |no |label |tag )?{NUM}$")


def _showing() -> bool:
    """Are the numbered tags on screen right now?"""
    inst = _inst
    if inst is None or getattr(inst, "shown", None) is None:
        return False
    try:
        return inst.clock() - inst.shown_at <= float(inst.cfg["timeout_s"])
    except Exception:
        return False


def _press_shown(t: str) -> tuple[str, dict] | None:
    m = _PRESS_SHOWN.match(t or "")
    if not m:
        return None
    n = parse_number(m.group("num"))
    if n and 1 <= n <= 999:
        return "labels", {"op": "click", "n": n, "ordinal_kind": "", "name": ""}
    return None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Fixed phrases (rule 27: whole requests only). A click changes something, so when
    a second hearing exists it must ask for the same click (a misheard "click 17" vs
    "click 70" never clicks)."""
    got = _decide(_norm(text))
    if got is None and _showing():
        # While the numbers show, "press five" / "hit 5" / "open 5" is that number
        # (2026-11-26 19:53: "Press five." went to the screen agent, which pressed the 5
        # key and the video jumped to 1:20).
        got = _press_shown(_norm(text))
    if got is None:
        return None
    if got[1]["op"] == "click" and alt and alt.strip():
        other = _decide(_norm(alt))
        if other is None or other[1]["op"] != "click":
            return None
        a, b = got[1], other[1]
        if (a["n"], a["ordinal_kind"]) != (b["n"], b["ordinal_kind"]) or \
                _key(a["name"]) != _key(b["name"]):
            return None
    return got


def asks(text: str) -> tuple[str, dict] | None:
    """After Claude said "I can't" for these words: the same phrases with a little more
    around them ("can you click on number five for me", "I want you to show numbers")."""
    t = _norm(text)
    t = re.sub(r"^(?:i want you to|i need you to|can you|could you|would you|will you|"
               r"jarvis|please|kindly)\s+", "", t)
    t = re.sub(r"^(?:i want you to|can you|could you|please)\s+", "", t)
    return _decide(t)


def _key(name: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", (name or "").lower()))


# ---- picking a target -----------------------------------------------------------------------------

def by_number(targets: list[Target], n: int) -> Target | None:
    return next((t for t in targets if t.n == n), None)


def by_ordinal(targets: list[Target], n: int, kind: str) -> Target | None:
    """The nth target of that kind in reading order (n = -1: the last). On a browser
    page OCR text counts as links when nothing is a real link."""
    pool = [t for t in targets if t.kind == kind]
    if kind == "link" and not pool:
        pool = [t for t in targets if t.kind == "text"]
    if not pool or n == 0:
        return None
    if n < 0:
        return pool[n] if -n <= len(pool) else None
    return pool[n - 1] if n <= len(pool) else None


SEARCHY = re.compile(r"search|find|query|look ?up", re.I)


def boxes(targets: list[Target], hint: str = "") -> list[Target]:
    pool = [t for t in targets if t.kind == "box"]
    if hint:
        if hint in ("url", "address"):
            named = [t for t in pool if re.search(r"address|url|location", t.name, re.I)]
        else:
            named = [t for t in pool if re.search(re.escape(hint) if hint != "search"
                                                  else SEARCHY.pattern, f"{t.name} {t.aid}",
                                                  re.I)]
        if named:
            return named
    return pool


def by_name(targets: list[Target], name: str) -> list[Target]:
    """Targets whose name fits: the best fit level only (exact > starts with > all the
    words in it), UIA before OCR, reading order."""
    want = _key(name)
    if not want:
        return []
    wwords = want.split()
    scored = []
    for t in targets:
        have = _key(t.name)
        if not have:
            continue
        hw = have.split()
        if have == want:
            s = 3
        elif hw[:len(wwords)] == wwords:
            s = 2
        elif all(w in hw for w in wwords):
            s = 1
        else:
            continue
        scored.append((s, t))
    if not scored:
        return []
    best = max(s for s, _ in scored)
    top = [t for s, t in scored if s == best]
    return sorted(top, key=lambda t: (t.source != "uia", t.n))


# ---- the tiers ----------------------------------------------------------------------------------------


class Restricted(str):
    """A refusal the box shows red ("Restricted", rule 32). `restricted` is True; the
    app's agent.is_refusal reads it (wiring in the report)."""
    restricted = True


CHAT_LOOK = ("That's a chat, so the numbers are only to look: I don't click in chats. "
             "Ask me to open someone's chat by name instead.")
CHANGED = "The window changed, so I didn't click."
PAGE_CHANGED = "The page changed, so I didn't click. Say 'show numbers' again."
CLICK_SAY = "Say 'click' and a number."


@dataclass
class Verdict:
    tier: str                    # "ok" | "hard" | "easy" | "look"
    text: str = ""               # refusal text (hard / look)
    kind: str = ""               # easier-tier kind (account, signin, consent, close, settings)
    word: str = ""
    what: str = ""               # what the question names ("Click 'Like'")


def judge(t: Target, page: str, page_why: str, under: list[tuple[str, str]],
          settings_section: str | None = None) -> Verdict:
    """The tier of one click on target t in a window of kind `page` (agent.classify),
    with `under` = (control type, name) of what UI Automation finds at the click point."""
    from . import agent
    if page == "blocked":
        return Verdict("hard", page_why or agent.BLOCK_MSG)
    if page == "look":
        return Verdict("look", agent.MAIL_MSG)
    if page == "chat":
        return Verdict("look", CHAT_LOOK)
    ctrl = t.ctrl
    if t.source == "ocr":
        # OCR can't tell a button from text: a short line is judged like a button
        # (stricter), a long one like a link or a title.
        ctrl = "ButtonControl" if len(t.name.split()) <= 4 else "HyperlinkControl"
    labels = [(ctrl, t.name)] + [(c, n) for c, n in (under or []) if (c, n) != (t.ctrl, t.name)]
    for c, n in labels:
        if agent.EXEC_RE.search(n or ""):
            return Verdict("hard", f'"{n[:40]}" is a program, installer or script, and I '
                                   "never open those. I didn't click it.")
        w = agent.risky_label(n, c)
        if w:
            return Verdict("hard", f"I won't click \"{n[:40]}\": I never {w} things there. "
                                   "I didn't click it.")
    if t.kind == "box" or ctrl in agent.EDIT_TYPES:
        label = f"{t.name} {t.aid}"
        if t.password or agent.SECRET_FIELD.search(label):
            return Verdict("hard", "That's a password, code or payment box, and I never "
                                   "touch those.")
        if agent.PUBLIC_FIELD.search(label):
            return Verdict("hard", "That box posts in public (a comment, post or review), "
                                   "and I never post.")
    if agent._closes(labels):
        tab = next((n for c, n in labels[1:] if n and c in ("TabItemControl",
                                                            "TitleBarControl")), "")
        return Verdict("easy", kind="close", word="close",
                       what=f"Close '{tab[:40]}'" if tab else "Close it")
    for c, n in labels:
        e = agent.easy_label(n, c)
        if e:
            return Verdict("easy", kind=e[0], word=e[1], what=f"Click '{n[:40]}'")
    if page == "settings":
        if settings_section is None or agent.SECURE_SECTION.search(settings_section) or any(
                agent.SECURE_SECTION.search(n or "") for _, n in labels):
            return Verdict("hard", "That's a security or account part of Settings (or I "
                                   "can't tell which part it is), and I never change those.")
        if t.ctrl in agent.NAV_TYPES:
            return Verdict("ok")
        return Verdict("easy", kind="settings", word="",
                       what=f"Change '{(t.name or 'that setting')[:40]}'")
    if page == "signin":
        return Verdict("easy", kind="signin", word="",
                       what=f"Sign in or out: click '{(t.name or 'that')[:40]}'")
    return Verdict("ok")


SITE_NAMES = {"youtube": "YouTube", "netflix": "Netflix", "spotify": "Spotify",
              "google": "Google", "github": "GitHub", "linkedin": "LinkedIn",
              "reddit": "Reddit", "amazon": "Amazon", "instagram": "Instagram",
              "chatgpt": "ChatGPT", "behance": "Behance", "x": "X", "twitter": "X"}


# The addresses these sites really have. Nothing is guessed from a name inside an address: amazon.shop,
# amazon-pay.com, amazon.evil.com and github.io (anybody's pages) are not theirs (2026-12-22).
_COUNTRIES = {
    "google": "ae at be bg ca ch cl cz de dk es fi fr gr hr hu ie it lk lt lu lv nl no pl pt ro rs ru se si sk",
    "amazon": "ae ca cn de eg es fr ie in it nl pl sa se sg"}
SITE_HOSTS = {
    **{f"{k}.com": n for k, n in SITE_NAMES.items() if k != "behance"},
    "behance.net": "Behance",
    **{f"{k}.{c}": SITE_NAMES[k] for k, ends in _COUNTRIES.items() for c in ends.split()}}
# Real subdomains with pages that anybody can make: the address says more than the name.
_ANYBODYS = ("sites.google.com", "script.google.com", "forms.google.com")


def _own(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def site_name(host: str) -> str:
    """"Amazon" for amazon.in and its real subdomains, "" for any other address."""
    host = (host or "").strip().lower().rstrip(".")
    if any(_own(host, x) for x in _ANYBODYS):
        return ""
    return next((n for d, n in SITE_HOSTS.items() if _own(host, d)), "")


def plain_host(host: str) -> str:
    """An address as he can read it: letters of another alphabet, which may look just like
    ours, show as xn--..."""
    out = []
    for x in (host or "").split("."):
        out.append(x if x.isascii() else "xn--" + x.encode("punycode").decode("ascii"))
    return ".".join(out)


def place_name(exe: str, host: str, title: str = "") -> str:
    """What the box calls the place: a site's friendly name only at its own address, else the
    address itself; without an address the app."""
    if host:
        return site_name(host) or plain_host(host)
    stem = re.sub(r"\.exe$", "", (exe or "").lower())
    return SITE_NAMES.get(stem, stem.title() if stem else (title[:30] or "this window"))


# ---- the page's parts ----------------------------------------------------------------------------------

ARIA_ROLE = 30101                                     # UIA property id
ASIDE = ("navigation", "complementary")               # never the main content
CHROME = (*ASIDE, "banner", "contentinfo")            # header and footer too, outside main


def counted(targets: list[Target], zones: list[tuple[str, tuple]]) -> list[Target] | None:
    """Of a web page's targets, those of its main content, by the page's landmarks
    (role, rect). None: the page has none, so nothing tells which part is which."""
    if not zones:
        return None
    mains = any(role == "main" for role, _ in zones)

    def within(t, roles):
        return any(role in roles and _inside(t.center, r) for role, r in zones)
    if mains:
        return [t for t in targets if within(t, ("main",)) and not within(t, ASIDE)]
    return [t for t in targets if not within(t, CHROME)]


# ---- the Windows side ----------------------------------------------------------------------------------

UIA_IDS = {"ControlType": 30003, "Name": 30005, "BoundingRectangle": 30001,
           "IsOffscreen": 30022, "IsEnabled": 30010, "AutomationId": 30011,
           "ClassName": 30012, "IsPassword": 30019}
UIA_TYPES = {"ButtonControl": 50000, "CheckBoxControl": 50002, "ComboBoxControl": 50003,
             "EditControl": 50004, "HyperlinkControl": 50005, "ListItemControl": 50007,
             "MenuItemControl": 50011, "RadioButtonControl": 50013, "TabItemControl": 50019,
             "TreeItemControl": 50024, "DataItemControl": 50029,
             "SplitButtonControl": 50031}
_TYPE_NAME = {v: k for k, v in UIA_TYPES.items()}
CONTENT_CLASSES = ("Chrome_RenderWidgetHostHWND",)


def walk_tree(root, max_nodes: int = 4000, max_depth: int = 40) -> list[dict]:
    """The slow way (and the tests' fake trees): every control under root as an element
    dict. A window closing mid-walk (COMError) ends that branch, not the scan."""
    out: list[dict] = []
    stack = [(root, 0)]
    while stack and len(out) < max_nodes:
        c, d = stack.pop()
        try:
            kids = list(c.GetChildren() or [])
        except Exception:
            continue
        for k in reversed(kids):
            try:
                r = k.BoundingRectangle
                rect = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                out.append({"type": k.ControlTypeName, "name": k.Name or "", "rect": rect,
                            "offscreen": bool(getattr(k, "IsOffscreen", False)),
                            "enabled": bool(getattr(k, "IsEnabled", True)),
                            "aid": getattr(k, "AutomationId", "") or "",
                            "cls": getattr(k, "ClassName", "") or "",
                            "password": bool(getattr(k, "IsPassword", False)), "ref": None})
            except Exception:
                continue
            if d + 1 < max_depth:
                stack.append((k, d + 1))
    return out


def _desktop_base():
    from .agent import Desktop as AgentDesktop
    return AgentDesktop


class Desktop(_desktop_base()):
    """The real Windows side: jarvis.agent.Desktop (foreground, rect, exe, url, title,
    labels_at, settings_section, SendInput click, cursor) plus the UIA scan, OCR,
    capture, DPI and "is it still there". Tests use a fake with the same methods."""

    def __init__(self, ocr: "OcrHelper | None" = None):
        super().__init__()
        self.ocr_helper = ocr or OcrHelper()

    def uia_elements(self, hwnd: int, limit: int = 4000) -> tuple[list[dict], tuple | None]:
        """(clickable elements, the browser page's rectangle or None), one cached call."""
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            try:
                return self._uia_cached(hwnd, limit)
            except Exception:
                log.debug("labels: cached UIA scan failed, walking instead", exc_info=True)
                root = auto.ControlFromHandle(hwnd)
                return walk_tree(root, max_nodes=limit), None

    def _uia_cached(self, hwnd: int, limit: int) -> tuple[list[dict], tuple | None]:
        from uiautomation import uiautomation as uia_core
        ua = uia_core._AutomationClient.instance().IUIAutomation
        root = ua.ElementFromHandle(hwnd)
        cache = ua.CreateCacheRequest()
        for pid in UIA_IDS.values():
            cache.AddProperty(pid)
        conds = [ua.CreatePropertyCondition(UIA_IDS["ControlType"], v)
                 for v in UIA_TYPES.values()]
        cond = conds[0]
        for c in conds[1:]:
            cond = ua.CreateOrCondition(cond, c)
        arr = root.FindAllBuildCache(4, cond, cache)               # TreeScope_Descendants
        out = []
        n = min(arr.Length if arr else 0, limit)
        for i in range(n):
            try:
                e = arr.GetElement(i)
                r = e.CachedBoundingRectangle
                out.append({"type": _TYPE_NAME.get(e.CachedControlType, ""),
                            "name": e.CachedName or "",
                            "rect": (int(r.left), int(r.top), int(r.right), int(r.bottom)),
                            "offscreen": bool(e.CachedIsOffscreen),
                            "enabled": bool(e.CachedIsEnabled),
                            "aid": e.CachedAutomationId or "", "cls": e.CachedClassName or "",
                            "password": bool(e.CachedIsPassword), "ref": None})
            except Exception:
                continue                                         # gone mid-scan (COMError)
        content = None
        try:
            c2 = ua.CreatePropertyCondition(UIA_IDS["ClassName"], CONTENT_CLASSES[0])
            el = root.FindFirstBuildCache(4, c2, cache)
            if el:
                r = el.CachedBoundingRectangle
                if r.right > r.left and r.bottom > r.top:
                    content = (int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            log.debug("labels: no page area", exc_info=True)
        return out, content

    def zones(self, hwnd: int) -> list[tuple[str, tuple]]:
        """The landmarks of the page on screen: [(ARIA role, rectangle)]."""
        import uiautomation as auto
        from uiautomation import uiautomation as uia_core
        with auto.UIAutomationInitializerInThread():
            ua = uia_core._AutomationClient.instance().IUIAutomation
            cache = ua.CreateCacheRequest()
            for pid in (UIA_IDS["BoundingRectangle"], UIA_IDS["IsOffscreen"], ARIA_ROLE):
                cache.AddProperty(pid)
            cond = ua.CreatePropertyCondition(ARIA_ROLE, "main")
            for role in CHROME:
                cond = ua.CreateOrCondition(cond, ua.CreatePropertyCondition(ARIA_ROLE, role))
            arr = ua.ElementFromHandle(hwnd).FindAllBuildCache(4, cond, cache)
            out = []
            for i in range(min(arr.Length if arr else 0, 200)):
                try:
                    e = arr.GetElement(i)
                    r = e.CachedBoundingRectangle
                    if not e.CachedIsOffscreen and r.right > r.left and r.bottom > r.top:
                        out.append((str(e.GetCachedPropertyValue(ARIA_ROLE)).lower(),
                                    (int(r.left), int(r.top), int(r.right), int(r.bottom))))
                except Exception:
                    continue
            return out

    def gray(self, rect) -> np.ndarray:
        from . import eyes
        from .netflix_flow import gray_of       # 32-bit sums (16 bits wrapped, 2026-11-27)
        return gray_of(eyes.capture(rect))

    def ocr(self, gray: np.ndarray) -> list[dict]:
        return self.ocr_helper.recognize(gray)

    def dpi_scale(self, hwnd: int) -> float:
        from .labels_window import scale_of_dpi
        try:
            import ctypes
            from ctypes import wintypes
            f = ctypes.WinDLL("user32").GetDpiForWindow
            f.argtypes, f.restype = [wintypes.HWND], wintypes.UINT
            return scale_of_dpi(f(hwnd))
        except Exception:
            return 1.0

    def still_there(self, t: Target, under: list[tuple[str, str]]) -> bool:
        """Is the target where it was? UIA: the control at its center now is it (by
        type and name; no COM object is kept between commands, they're tied to the
        thread that read them). OCR: the picture under it hasn't changed much."""
        if t.source == "uia":
            return uia_still_there(t, under)
        if t.crop is None:
            return True
        try:
            now = self.gray(t.rect)
            return same_picture(t.crop, now)
        except Exception:
            return False


def uia_still_there(t: Target, under: list[tuple[str, str]]) -> bool:
    """The control under t's center (and up to 3 parents, agent.Desktop.labels_at) is t:
    same control type and same name (a nameless target: same type)."""
    want = _key(t.name)
    for c, n in under or []:
        if c == t.ctrl and (_key(n) == want or not want or not _key(n)):
            return True
    return False


def same_picture(a: np.ndarray, b: np.ndarray, limit: float = 28.0) -> bool:
    """Two gray crops of the same place: still the same thing? (mean difference)"""
    if a is None or b is None:
        return True
    if a.shape != b.shape:
        h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
        if h < 2 or w < 2:
            return False
        a, b = a[:h, :w], b[:h, :w]
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) <= limit


class OcrHelper:
    """jarvis/ocr.ps1, started on first use and kept open (PowerShell + Windows OCR load
    in ~0.4-1 s; then a full-HD window took 430-570 ms on this PC, measured 2026-11-20
    with a game running; a small synthetic picture 25-75 ms). Idle it uses no CPU.
    Closed by labels.stop() and with Jarvis (a job object)."""

    START_TIMEOUT_S = 10.0
    TIMEOUT_S = 6.0

    def __init__(self, script: Path = SCRIPT):
        self.script = script
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._fresh = False

    def _start(self) -> None:
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(self.script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            from .brain import _kill_with_parent        # closes with Jarvis (a design rule)
            _kill_with_parent(self._proc)
        except Exception:
            log.debug("labels: couldn't tie the OCR helper to Jarvis", exc_info=True)
        self._lines = queue.Queue()
        proc, lines = self._proc, self._lines

        def read() -> None:
            for line in proc.stdout:
                lines.put(line)
        threading.Thread(target=read, daemon=True, name="ocr-helper").start()
        self._fresh = True

    def recognize(self, gray: np.ndarray) -> list[dict]:
        g = np.ascontiguousarray(gray, np.uint8)
        h, w = g.shape[:2]
        head = json.dumps({"cmd": "ocr", "w": int(w), "h": int(h), "n": int(w * h)})
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            timeout = self.START_TIMEOUT_S if self._fresh else self.TIMEOUT_S
            while not self._lines.empty():
                self._lines.get_nowait()
            try:
                self._proc.stdin.write(head.encode("utf-8") + b"\n" + g.tobytes())
                self._proc.stdin.flush()
                line = self._lines.get(timeout=timeout)
            except Exception as e:
                self.close()
                raise RuntimeError(f"OCR helper didn't answer ({e.__class__.__name__})")
            self._fresh = False
        res = json.loads(line.decode("utf-8", "replace").lstrip("﻿"))
        if not res.get("ok"):
            raise RuntimeError(res.get("error") or "OCR failed")
        lines = res.get("lines") or []
        return [lines] if isinstance(lines, dict) else list(lines)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass


# ---- one scan -----------------------------------------------------------------------------------------

@dataclass
class Scan:
    hwnd: int
    rect: tuple[int, int, int, int]
    targets: list[Target]
    exe: str = ""
    title: str = ""
    url: str = ""
    page: str = "ok"
    why: str = ""
    scale: float = 1.0
    ms: dict = field(default_factory=dict)
    every: list = field(default_factory=list)     # all targets, also those past max_labels
    region: tuple | None = None                   # a browser's page area


class Labels:
    """The feature: scans, tags, clicks. One per app (module functions use `_inst`)."""

    def __init__(self, cfg: dict | None = None, desk=None, window=None, clock=None,
                 hooks=None):
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        self._desk = desk
        self._window = window
        self.clock = clock or time.monotonic
        self.hooks = hooks
        self.shown: Scan | None = None
        self.shown_at = 0.0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None

    @property
    def desk(self):
        if self._desk is None:
            self._desk = Desktop()
        return self._desk

    @property
    def window(self):
        if self._window is None:
            from .labels_window import LabelWindow
            self._window = LabelWindow()
        return self._window

    # ---- scanning ----

    def scan(self, hwnd: int) -> Scan:
        from . import agent, eyes
        eyes._per_monitor_dpi()
        d = self.desk
        t0 = time.perf_counter()
        rect = tuple(d.rect(hwnd))
        exe, title = d.exe(hwnd), d.title(hwnd)
        url = d.url(hwnd) if exe in agent.BROWSERS else ""
        page, why = agent.classify(exe, title, url)
        elems, content = d.uia_elements(hwnd, int(self.cfg["uia_max"]))
        uia = from_elements(elems, rect)
        t1 = time.perf_counter()
        ocr: list[Target] = []
        mode = str(self.cfg.get("ocr", "auto"))
        browser = exe in agent.BROWSERS
        region = rect
        if browser and content:
            region = _inter(content, rect)
        in_region = [t for t in uia if _inside(t.center, region)]
        want_ocr = mode == "always" or (mode == "auto" and (
            browser or len(in_region) < int(self.cfg["ocr_min_uia"])))
        if want_ocr and page != "blocked" and region[2] - region[0] > 8 and \
                region[3] - region[1] > 8:
            try:
                hid = False
                if self.shown is not None and not getattr(self.window, "excluded", True):
                    self.window.hide()                  # never OCR our own tags
                    hid = True
                gray = d.gray(region)
                s = float(self.cfg.get("ocr_upscale") or 1.0)
                if d.dpi_scale(hwnd) >= 1.2:
                    s = 1.0                              # 125%+ text is big enough
                pic = _resize(gray, s) if s != 1.0 else gray
                ocr = ocr_targets(d.ocr(pic), region, s, gray)
                if hid:
                    self._redraw()
            except Exception as e:
                log.info("labels: OCR failed (%s)", e)
        t2 = time.perf_counter()
        every = reading_order(merge(uia, ocr))
        targets = every[: int(self.cfg["max_labels"])]
        return Scan(hwnd, rect, targets, exe, title, url, page, why, d.dpi_scale(hwnd),
                    {"uia_ms": round((t1 - t0) * 1000), "ocr_ms": round((t2 - t1) * 1000),
                     "uia": len(uia), "ocr": len(ocr)},
                    every, region if browser and content else None)

    def front(self) -> int:
        d = self.desk
        hwnd = int(d.foreground() or 0)
        if not hwnd or d.is_shell(hwnd):
            return 0
        return hwnd

    # ---- tags on screen ----

    def show(self) -> str:
        hwnd = self.front()
        if not hwnd:
            return "There's no app window in front to put numbers on."
        sc = self.scan(hwnd)
        if sc.page == "blocked":
            return Restricted(sc.why or "I don't put numbers on that window.")
        if not sc.targets:
            self.hide()
            return "I couldn't find anything to click in this window."
        with self._lock:
            self.shown, self.shown_at = sc, self.clock()
        ok = self._redraw()
        if not ok:
            with self._lock:
                self.shown = None
            return "I couldn't draw the numbers on the screen."
        self._start_watch()
        n = len(sc.targets)
        place = place_name(sc.exe, _host(sc.url), sc.title)
        tail = (" They're only to look: I don't click in chats or mail."
                if sc.page in ("chat", "look") else f" {CLICK_SAY}")
        return f"{n} numbers on {place}.{tail}"

    def _redraw(self) -> bool:
        sc = self.shown
        if sc is None:
            return False
        items = [(str(t.n), t.rect) for t in sc.targets]
        return bool(self.window.show(items, sc.rect, sc.scale))

    def hide(self, why: str = "") -> None:
        with self._lock:
            was, self.shown = self.shown, None
        if was is not None:
            log.info("labels: hidden (%s)", why or "asked")
            try:
                self.window.hide()
            except Exception:
                log.debug("labels: hide failed", exc_info=True)

    def watch_step(self) -> bool:
        """One check while tags show: gone after the time limit, or when another window
        is in front, or the window moved. True while they still show."""
        sc = self.shown
        if sc is None:
            return False
        if self.clock() - self.shown_at > float(self.cfg["timeout_s"]):
            self.hide("time")
            return False
        d = self.desk
        try:
            fg = int(d.foreground() or 0)
            if not d.same_window(fg, sc.hwnd):
                self.hide("another window")
                return False
            if tuple(d.rect(sc.hwnd)) != sc.rect:
                self.hide("the window moved")
                return False
        except Exception:
            self.hide("window check failed")
            return False
        return True

    def _start_watch(self) -> None:
        if self._watcher is not None and self._watcher.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            from . import eyes
            eyes._per_monitor_dpi()
            while not self._stop.wait(float(self.cfg["watch_s"])):
                if not self.watch_step():
                    return
        self._watcher = threading.Thread(target=loop, daemon=True, name="labels-watch")
        self._watcher.start()

    def stop(self) -> None:
        self._stop.set()
        self.hide("stop")
        w = self._watcher
        if w is not None:
            w.join(1.0)
        if self._window is not None:
            try:
                self._window.close()
            except Exception:
                pass
        d = self._desk
        helper = getattr(d, "ocr_helper", None)
        if helper is not None:
            try:
                helper.close()
            except Exception:
                pass

    # ---- picking ----

    def _current(self, hwnd: int | None = None) -> Scan | None:
        """The tags showing (if still the window in front), else None."""
        sc = self.shown
        if sc is None:
            return None
        if self.clock() - self.shown_at > float(self.cfg["timeout_s"]):
            self.hide("time")
            return None
        if hwnd and hwnd != sc.hwnd:
            return None
        return sc

    def click_number(self, n: int):
        sc = self._current()
        if sc is None:
            return "There are no numbers on the screen. Say 'show numbers' first."
        t = by_number(sc.targets, n)
        if t is None:
            return f"There's no number {n}. The numbers go from 1 to {len(sc.targets)}."
        return self.click(sc, t)

    def _scan_for(self, hwnd: int | None) -> Scan | str:
        hwnd = hwnd or self.front()
        if not hwnd:
            return "There's no app window in front."
        cur = self._current(hwnd)
        if cur is not None:
            return cur
        return self.scan(hwnd)

    def click_ordinal(self, n: int, kind: str, name: str = "", hwnd: int | None = None):
        sc = self._scan_for(hwnd)
        if isinstance(sc, str):
            return sc
        if kind == "box" and n == 0:
            pool = boxes(sc.targets, name)
            if not pool:
                return "I couldn't find a text box in this window."
            if len(pool) > 1:
                return self._which(sc, pool, "text boxes")
            return self.click(sc, pool[0])
        word = {"link": "link", "button": "button", "box": "box", "check": "check box",
                "item": "item"}.get(kind, kind)
        if kind == "box" and name:
            pool = boxes(sc.targets, name)
        else:
            pool = self._ordinal_pool(sc, kind)
            if pool is None:
                return self._cannot_tell(sc, f"the {_ordinal_word(n)} {word}")
        t = by_ordinal(pool, n, kind)
        if t is None:
            count = len([x for x in pool if x.kind == kind])
            return (f"I couldn't find the {_ordinal_word(n)} {word} here"
                    + (f" (I see {count})." if count else "."))
        return self.click(sc, t)

    def _ordinal_pool(self, sc: Scan, kind: str) -> list[Target] | None:
        """What "the first ..." counts. On a web page: the page itself, not the browser's
        bars, and its main content. None: more than one link, and nothing tells where the
        main content starts. Where click() refuses anyway, it just refuses."""
        from . import agent
        pool = sc.every or sc.targets
        if sc.exe not in agent.BROWSERS or sc.page in ("chat", "look", "blocked"):
            return pool
        if sc.region:
            pool = [t for t in pool if _inside(t.center, sc.region)]
        try:
            zones = self.desk.zones(sc.hwnd)
        except Exception:
            log.debug("labels: no landmarks", exc_info=True)
            zones = []
        main = counted(pool, zones)
        if any(t.kind == kind for t in main or ()):
            return main
        if kind == "link" and len([t for t in pool if t.kind in ("link", "text")]) > 1:
            return None
        return pool

    def _cannot_tell(self, sc: Scan, what: str) -> str:
        """Numbers up, and he picks."""
        with self._lock:
            self.shown, self.shown_at = sc, self.clock()
        if not self._redraw():
            with self._lock:
                self.shown = None
            return f"I can't tell which is {what} on this page, so I didn't click."
        self._start_watch()
        return f"I can't tell which is {what} here, so I put numbers on the page. {CLICK_SAY}"

    def click_named(self, name: str, hwnd: int | None = None):
        sc = self._scan_for(hwnd)
        if isinstance(sc, str):
            return sc
        found = by_name(sc.targets, name)
        if not found:
            return f"I couldn't find '{name}' in this window."
        if len(found) > 1 and len({_key(t.name) for t in found}) == 1 and \
                all(t.source == found[0].source for t in found):
            return self._which(sc, found, f"'{found[0].label()}'")
        return self.click(sc, found[0])

    def _which(self, sc: Scan, pool: list[Target], what: str) -> str:
        """More than one fits: tag them all and ask for a number."""
        with self._lock:
            self.shown, self.shown_at = sc, self.clock()
        if not self._redraw():
            with self._lock:
                self.shown = None
        else:
            self._start_watch()
        nums = ", ".join(str(t.n) for t in pool[:12])
        return f"There are {len(pool)} {what}: numbers {nums}. {CLICK_SAY}"

    # ---- clicking ----

    def click(self, sc: Scan, t: Target, confirmed: bool = False):
        from . import agent, eyes, tools
        eyes._per_monitor_dpi()          # rects in physical pixels on this thread too
        d = self.desk
        if not d.same_window(int(d.foreground() or 0), sc.hwnd) or \
                tuple(d.rect(sc.hwnd)) != sc.rect:
            self.hide("window changed")
            return CHANGED
        x, y = t.center
        if not _inside((x, y), sc.rect):
            return PAGE_CHANGED
        under = d.labels_at(x, y)
        section = d.settings_section(sc.hwnd) if sc.page == "settings" else None
        v = judge(t, sc.page, sc.why, under, section)
        if v.tier in ("hard", "look"):
            return Restricted(v.text)
        if v.tier == "easy" and not confirmed:
            place = place_name(sc.exe, _host(sc.url), sc.title)
            host = agent.page_host(sc.url) if sc.url else ""
            question = f"{v.what} on {place}? Say 'allowed, allowed'."

            def resume():
                return self._resume(sc, t, host)
            return tools.Confirm(question, resume,
                                 kind=agent.confirm_kind(v.kind, question))
        if not d.still_there(t, under):
            self.hide("page changed")
            return PAGE_CHANGED
        self.hide("clicked")
        try:
            old = d.cursor()
        except Exception:
            old = None
        try:
            d.click(x, y, 1)
        finally:
            if old is not None:
                try:
                    d.set_cursor(*old)
                except Exception:
                    pass
        name = t.label()
        return f"Clicked {t.n}" + (f", '{name}'." if name else ".") if t.n else \
            (f"Clicked '{name}'." if name else "Clicked it.")

    def _resume(self, sc: Scan, t: Target, host: str):
        """After "allowed, allowed": the same window, page and control, then one click."""
        from . import agent
        d = self.desk
        if not d.same_window(int(d.foreground() or 0), sc.hwnd) or \
                tuple(d.rect(sc.hwnd)) != sc.rect:
            return agent.CHANGED_MSG
        if host:
            url = d.url(sc.hwnd)
            if agent.page_host(url) != host:
                return agent.CHANGED_MSG
        now = self.scan(sc.hwnd)
        same = [x for x in by_name(now.targets, t.name) if _key(x.name) == _key(t.name)
                and abs(x.center[0] - t.center[0]) <= 12
                and abs(x.center[1] - t.center[1]) <= 12] if t.name else []
        if not same:
            return agent.CHANGED_MSG
        return self.click(now, replace(same[0], n=t.n), confirmed=True)


def _host(url: str) -> str:
    if not url:
        return ""
    from .agent import page_host
    return page_host(url)


def _ordinal_word(n: int) -> str:
    if n == -1:
        return "last"
    words = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth",
             7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}
    return words.get(n, f"number {n}")


def _resize(gray: np.ndarray, s: float) -> np.ndarray:
    from PIL import Image
    h, w = gray.shape[:2]
    img = Image.fromarray(gray).resize((max(1, round(w * s)), max(1, round(h * s))),
                                       Image.BILINEAR)
    return np.asarray(img, np.uint8)


# ---- module contract ----------------------------------------------------------------------------------

_inst: Labels | None = None


def enable(cfg: dict | None = None, desk=None, window=None, clock=None, hooks=None) -> Labels:
    """Turn the feature on (the app calls this at startup; tests pass fakes)."""
    global _inst
    if _inst is not None:
        _inst.stop()
    _inst = Labels(cfg, desk=desk, window=window, clock=clock, hooks=hooks)
    return _inst


def enabled() -> bool:
    return _inst is not None


def start(hooks=None) -> None:
    if _inst is not None and hooks is not None:
        _inst.hooks = hooks


def stop() -> None:
    """Tags hidden, the tag window and the OCR helper closed (a design rule)."""
    global _inst
    inst, _inst = _inst, None
    if inst is not None:
        inst.stop()


def targets(hwnd: int | None = None) -> list[Target]:
    """The numbered targets of a window (the one in front by default), without tags."""
    if _inst is None:
        return []
    h = hwnd or _inst.front()
    return _inst.scan(h).targets if h else []


def click_named(name: str, hwnd: int | None = None):
    """Click a control by its name ("like" on a YouTube page) with every check: returns
    the box text, a `Restricted` refusal, or a tools.Confirm for the easier tier."""
    if _inst is None:
        return "Click by numbers is off."
    return _inst.click_named(name, hwnd)


def plan(name: str, args: dict):
    if name not in ACTIONS:
        return None
    from . import tools
    args = dict(args or {})
    op = str(args.get("op") or "").lower()
    if op not in ("show", "hide", "click"):
        raise tools.ToolError("labels needs op show, hide or click")
    n = args.get("n") or 0
    try:
        n = int(n)
    except (TypeError, ValueError):
        raise tools.ToolError("labels: n must be a number")
    kind = str(args.get("ordinal_kind") or "").lower()
    if kind and kind not in ("link", "button", "box", "check", "item"):
        raise tools.ToolError("labels: ordinal_kind must be link, button or box")
    nm = " ".join(str(args.get("name") or "").split())

    def need():
        if _inst is None:
            return "Click by numbers is off."
        return None

    def com():
        # UI Automation needs COM on the thread a plan runs on (the real side only).
        if _inst is not None and isinstance(_inst._desk, Desktop):
            import uiautomation as auto
            return auto.UIAutomationInitializerInThread()
        return contextlib.nullcontext()

    if op == "show":
        def run():
            if need():
                return need()
            with com():
                return _inst.show()
        return tools.Plan("Show numbers", run)
    if op == "hide":
        def run():
            if _inst is None:
                return ""
            _inst.hide("asked")
            return "Numbers hidden."
        return tools.Plan("Hide numbers", run)
    if not n and not kind and not nm:
        raise tools.ToolError("labels click needs a number, a kind or a name")

    def run():
        off = need()
        if off:
            return off
        with com():
            if kind:
                return _inst.click_ordinal(n, kind, nm)
            if n:
                return _inst.click_number(n)
            return _inst.click_named(nm)
    if kind:
        label = f"Click the {_ordinal_word(n) + ' ' if n else ''}{kind}"
    elif n:
        label = f"Click {n}"
    else:
        label = f"Click '{nm}'"
    return tools.Plan(label, run)


COMMANDS = [
    {"bucket": "apps", "action": "labels",
     "say": ["show numbers", "show labels", "number the buttons", "label this",
             "numbers dikhao"],
     "does": "Puts numbered tags on the buttons, links and boxes of the window in front.",
     "notes": ["tags go away after a click, a window change, 'hide numbers' or 60 s",
               "free and local (Windows OCR for web pages)", "Hindi works",
               "works during games (CPU only)"]},
    {"bucket": "apps", "action": "labels",
     "say": ["click 7", "click number 12", "7 pe click karo", "tap 3"],
     "does": "Clicks the thing with that number.",
     "notes": ["like, subscribe, sign in, closing need 'allowed, allowed'",
               "never deletes, buys, sends, posts or signs out",
               "chats and mail: look only"]},
    {"bucket": "apps", "action": "labels",
     "say": ["open the third link", "click the second button", "click the text box",
             "click the search box", "teesra link kholo"],
     "does": "Clicks a link, button or box by its place on the page.",
     "notes": ["a text box is only clicked: Jarvis doesn't type there"]},
    {"bucket": "apps", "action": "labels",
     "say": ["click Play", "click on Shorts", "click the like button", "tap Subscriptions"],
     "does": "Clicks a button or link by its name.",
     "notes": ["like / subscribe need 'allowed, allowed'"]},
    {"bucket": "apps", "action": "labels",
     "say": ["hide numbers", "hide labels", "numbers off", "numbers hatao"],
     "does": "Takes the numbered tags off the screen.", "notes": []},
]
