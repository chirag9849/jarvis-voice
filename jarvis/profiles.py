"""The "Who's watching?" profile picker on Netflix, Prime Video and JioHotstar.

Design note: "it always gets stuck on the 'Which profile to choose?' page.
It should instantly ask me which profile to choose, and I can say, 'Profile 1, 2, 3, 4,
5,' and it can choose quickly. Or a better way would be to just pre-record what profile I
am choosing, and if I ever want to change my default profile setting, I can just tell it
to Jarvis directly." (13:06: "play Mockingjay Part 1" opened Netflix's search, the page
asked who's watching and the eyes stopped with PROFILE.)

What this does:
  - a saved default profile per site (data/profiles.json once enabled): the name as the
    page shows it and its place (1-5, left to right)
  - at_picker(site, win): when a play / open flow lands on the picker (Netflix's
    /ProfilesGate or "Who's watching?" read by OCR at any address; Prime's and Hotstar's
    own pages, by address or OCR), Windows' own OCR (CPU, free, the helper the flows
    already use) reads the profile names under the pictures. With a default: its picture
    is clicked (by name, else by place), checked that the page left the picker -> Picked
    (the flow carries on, or wrap() runs the request again). No default -> PickerAsk:
    wrap() turns it into "Which Netflix profile? Say its name or number."; his answer
    ("profile 2", "2", "the second one", "doosra", a name) is clicked, saved as the
    default, said once, and the request runs again.
  - fixed phrases (a feature module, jarvis.extras): "set my Netflix profile to Arjun",
    "use profile 2 on Netflix", "change my default Netflix profile", "what's my Netflix
    profile", the same for Prime Video and Hotstar. No model, free.

Never clicked: Manage / Add / Edit profile, a Kids profile, a profile lock or PIN prompt
("That profile has a lock; pick it yourself."), account, sign-out or plan pages. The eyes
(paid) stay the last try of the flows; their PROFILE answer comes here.

Off until enable() (the app's extras.enable_all): at_picker returns None and every flow
keeps its old message. Tests enable it with a temp store and a fake Screen.
"""
from __future__ import annotations

import ctypes
import difflib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("jarvis")

SITES = {"netflix": "Netflix", "prime": "Prime Video", "hotstar": "JioHotstar"}
LOOK_WAIT_S = 2.5        # a picker page just opened: OCR again until it shows, this long
LOOK_EVERY_S = 0.4
LEAVE_S = 5.0            # after the click: the page must leave the picker within this
LEAVE_EVERY_S = 0.5
RERUNS = 2               # the request runs again at most this often after a pick
MAX_PLACE = 8

LOCK_NOTE = "That profile has a lock; pick it yourself."
KIDS_NOTE = "That's a Kids profile; pick it yourself."


def _manage_note(site: str) -> str:
    return (f"{SITES[site]} is on its profile settings, which I don't touch. Pick your "
            "profile there.")


def _old_note(site: str) -> str:
    return f"{SITES[site]} is asking who's watching. Pick your profile, then ask me again."


# ---- what a flow gets back ------------------------------------------------------------

class Gate(str):
    """netflix_flow's Desktop.click_play saw "Who's watching?": the old box text, marked
    so the flow can hand the page to at_picker."""


class Picked(str):
    """The default profile was clicked and the page left the picker. The text is what
    the box says if nothing runs the request again (wrap does)."""

    def __new__(cls, site: str, name: str):
        s = super().__new__(cls, f"I picked {name} on {SITES[site]}. Ask me again if it "
                                 "doesn't start.")
        s.site, s.name = site, name
        return s


class PickerAsk(str):
    """The picker shows and no default is saved: wrap() asks which one. The text is the
    old box message, for any caller that doesn't wrap."""

    def __new__(cls, site: str, win, names=(), note: str = "", why: str = ""):
        s = super().__new__(cls, _old_note(site))
        s.site, s.win, s.names, s.note = site, win, list(names), note
        s.why = why            # "alike" (two names like the saved one: never the eyes),
        return s               # "count", "unseen", or "" (nothing saved)


# ---- the saved defaults ---------------------------------------------------------------

class Store:
    """site -> {"name": as the page shows it, "place": 1-5 or None, "set": when}."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.data: dict = {}
        self._lock = threading.Lock()

    def load(self) -> None:
        if self.path is None:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = {k: dict(v) for k, v in raw.items()
                         if k in SITES and isinstance(v, dict)} if isinstance(raw, dict) else {}
        except FileNotFoundError:
            self.data = {}
        except Exception as e:
            log.warning("profiles: %s isn't readable (%s); starting empty", self.path,
                        e.__class__.__name__)
            self.data = {}

    def get(self, site: str) -> dict | None:
        d = self.data.get(site)
        if not isinstance(d, dict):
            return None
        name = str(d.get("name") or "").strip()
        place = d.get("place")
        place = place if _place_ok(place) else None
        if not name and place is None:
            return None
        return {"name": name, "place": place}

    def put(self, site: str, name: str = "", place: int | None = None) -> None:
        with self._lock:
            self.data[site] = {"name": " ".join(str(name or "").split()),
                               "place": place if isinstance(place, int) else None,
                               "set": time.strftime("%Y-%m-%d %H:%M")}
            self._save()
        log.info("profiles: %s default -> %r (place %s)", site, name, place)

    def clear(self, site: str) -> None:
        with self._lock:
            self.data.pop(site, None)
            self._save()
        log.info("profiles: %s default cleared", site)

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False),
                           encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            log.info("profiles: couldn't save %s", self.path, exc_info=True)


STORE = Store()                 # in memory only until enable() points it at data/


def _place_ok(place) -> bool:
    """1 to MAX_PLACE from the left, or -1 = the last one."""
    return isinstance(place, int) and not isinstance(place, bool) and \
        (place == -1 or 1 <= place <= MAX_PLACE)


def describe(site: str, d: dict | None) -> str:
    """"Arjun (profile 1)" / "Arjun" / "profile 2" / "the last profile"."""
    if not d:
        return ""
    name, place = d.get("name") or "", d.get("place")
    where = "the last profile" if place == -1 else f"profile {place}"
    if name and place:
        return f"{name} ({where})"
    return name or where


# ---- reading the page (OCR lines: {"t": text, "w": [[word, x, y, w, h], ...]}) -------

def _norm(text: str) -> str:
    t = str(text or "").lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"[^a-z0-9' +]+", " ", t)
    return " ".join(t.split())


_PICKER = re.compile(r"who\W{0,2}s?\s*watching|who is watching|"
                     r"(?:choose|select|pick) (?:a |your |the )?profile|kaun dekh raha")
_LOCK = re.compile(r"profile lock|enter (?:your |the |a )?(?:\d.digit )?pin\b|forgot (?:your )?"
                   r"pin|\bpin\b (?:to|for) (?:access|this profile|watch)|parental (?:pin|"
                   r"control)|this profile is locked|profile is locked")
_MANAGE = re.compile(r"manage profiles?|edit profiles?|profile settings|"
                     r"add (?:a |new )?profile")
_NOT_NAME = re.compile(r"who\W{0,2}s?\s*watching|who is watching|^\+|\b(?:add|manage|edit|"
                       r"done|cancel|settings?|account|help|sign ?out|log ?out|sign ?in|"
                       r"exit|switch|delete|remove|learn|more|lock|pin|choose|select|"
                       r"profiles?|netflix|prime|video|hotstar|jiohotstar|disney|plan|"
                       r"subscribe|kaun|dekh)\b")
_KIDS = re.compile(r"\b(?:kids?|children|child|junior|little ones)\b")


@dataclass
class Tile:
    name: str
    place: int
    point: tuple            # where the click goes: the picture above the name
    box: tuple              # the name's box in screen pixels


@dataclass
class Look:
    kind: str               # picker | lock | manage | "" (none of them)
    tiles: list = field(default_factory=list)
    text: str = ""
    places_ok: bool = True  # the names read can be counted as places (no tile missed)
    loaded: bool = False    # the site's own menu shows: a loaded page, not the picker

    @property
    def names(self) -> list[str]:
        return [t.name for t in self.tiles]


def _words(ln) -> list:
    return sorted([w for w in ln.get("w") or [] if isinstance(w, (list, tuple)) and len(w) >= 5],
                  key=lambda w: w[1])


def _box(ws) -> tuple:
    return (min(w[1] for w in ws), min(w[2] for w in ws),
            max(w[1] + w[3] for w in ws), max(w[2] + w[4] for w in ws))


def _segments(lines) -> list[tuple[str, tuple]]:
    """OCR lines cut where words sit far apart (names side by side read as one line)."""
    out = []
    for ln in lines or []:
        if not isinstance(ln, dict):
            continue
        ws = _words(ln)
        if not ws:
            continue
        h = max(1, sorted(w[4] for w in ws)[len(ws) // 2])
        cur = [ws[0]]
        for w in ws[1:]:
            if w[1] - (cur[-1][1] + cur[-1][3]) > 1.0 * h:
                out.append((" ".join(str(x[0]) for x in cur), _box(cur)))
                cur = [w]
            else:
                cur.append(w)
        out.append((" ".join(str(x[0]) for x in cur), _box(cur)))
    return out


def _centre(b) -> float:
    return (b[0] + b[2]) / 2


def _even(row) -> bool:
    """The names sit evenly apart (no picture between two of them without a name)."""
    xs = sorted(_centre(b) for _, b in row)
    if len(xs) < 3:
        return True
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    return max(gaps) <= 1.5 * max(1.0, min(gaps))


def _complete(row, width: int) -> bool:
    """Every picture of the row has its name read: the names sit evenly apart and the
    row is centred on the page (all three sites centre it; a name OCR dropped at either
    end moves the middle by half a step)."""
    xs = sorted(_centre(b) for _, b in row)
    mid, page_mid = (xs[0] + xs[-1]) / 2, width / 2
    if len(xs) == 1:
        return abs(mid - page_mid) <= 0.05 * width
    step = min(b - a for a, b in zip(xs, xs[1:]))
    return _even(row) and abs(mid - page_mid) <= 0.35 * max(1.0, step)


_ADD_TILE = re.compile(r"^\+?\s*add (?:a |new )?profile$")


def _with_add_tiles(row, adds) -> list:
    """The row plus the "Add Profile" tiles on its line: that tile is a picture place
    too (always the last one), so the named ones are only centred with it counted
    (2026-11-27: a picker with "Add Profile" never let a saved place be clicked)."""
    if not row or not adds:
        return row
    rb = row[0][1]
    cy, h = (rb[1] + rb[3]) / 2, max(1, rb[3] - rb[1])
    near = [a for a in adds if abs((a[1][1] + a[1][3]) / 2 - cy) <= 0.7 * max(h, a[1][3] - a[1][1])]
    if not near:
        return row
    right = max(_centre(b) for _, b in row)
    return row + [a for a in near if _centre(a[1]) > right]


def _tiles(lines, region) -> tuple[list[Tile], bool]:
    """The profile names left to right, and whether their order can be trusted as the
    places 1, 2, 3 (no picture without a name read, one clear row of names)."""
    heading = None
    for ln in lines or []:
        if isinstance(ln, dict) and _PICKER.search(_norm(ln.get("t", ""))):
            ws = _words(ln)
            if ws:
                b = _box(ws)
                heading = b[3] if heading is None else max(heading, b[3])
    cands, adds = [], []
    for text, b in _segments(lines):
        n = _norm(text).strip("' ")
        if _ADD_TILE.match(n) and (heading is None or b[1] >= heading):
            adds.append((text, b))
        if not n or not re.search(r"[a-z]", n) or len(n.split()) > 3 or len(n) > 24:
            continue
        if _NOT_NAME.search(n):
            continue
        if heading is not None and b[1] < heading:
            continue
        cands.append((text.strip(" .,:;!?"), b))
    rows: list[list] = []
    for text, b in sorted(cands, key=lambda c: (c[1][1] + c[1][3]) / 2):
        cy, h = (b[1] + b[3]) / 2, max(1, b[3] - b[1])
        for row in rows:
            rb = row[0][1]
            if abs((rb[1] + rb[3]) / 2 - cy) <= 0.7 * max(h, rb[3] - rb[1]):
                row.append((text, b))
                break
        else:
            rows.append([(text, b)])
    if not rows:
        return [], False
    # An evenly spaced row first (pictures sit evenly; stray words don't), then the one
    # with the most names; ties: the higher one.
    order = sorted(range(len(rows)), key=lambda i: (not _even(rows[i]), -len(rows[i]), i))
    best = rows[order[0]]
    width = region[2] - region[0]
    rival = len(order) > 1 and len(rows[order[1]]) == len(best) and len(best) >= 2
    places_ok = (len(best) <= MAX_PLACE and not rival
                 and _complete(_with_add_tiles(best, adds), width))
    out = []
    for i, (text, b) in enumerate(sorted(best, key=lambda c: c[1][0])[:MAX_PLACE]):
        h = max(1, b[3] - b[1])
        x = region[0] + (b[0] + b[2]) // 2
        y = b[1] - int(2.5 * h)
        if heading is not None:
            y = max(y, heading + h)
        y = region[1] + max(0, y)
        out.append(Tile(text, i + 1, (x, y), (region[0] + b[0], region[1] + b[1],
                                               region[0] + b[2], region[1] + b[3])))
    return out, places_ok


# The site's own menu: the page is loaded and isn't the picker (no need to wait longer).
_NAV = re.compile(r"\b(?:home|tv shows|movies|my list|new popular|browse by languages|"
                  r"categories|live tv|sports|my space|store|subscriptions)\b")


def read(lines, region) -> Look:
    """What OCR read on the page: the picker (with its names), a lock / PIN prompt, the
    profile settings, or none of them."""
    text = " ".join(_norm(ln.get("t", "")) for ln in lines or [] if isinstance(ln, dict))
    if _LOCK.search(text):
        return Look("lock", text=text)
    if _PICKER.search(text):
        tiles, ok = _tiles(lines, region)
        return Look("picker", tiles, text, ok)
    if _MANAGE.search(text):
        return Look("manage", text=text)
    return Look("", text=text, loaded=len(set(_NAV.findall(text))) >= 2)


def picker_url(site: str, url: str | None) -> bool:
    """An address that may be the site's profile picker (Netflix /ProfilesGate, a Prime
    or Hotstar profile / onboarding page): only a hint, OCR decides before any click."""
    path = re.split(r"[?#]", str(url or ""), maxsplit=1)[0].lower()
    return bool(path) and bool(re.search(r"profile|onboarding", path))


def _score(have: str, want: str) -> float:
    """How well a name read matches the one wanted: the whole, or word by word (every
    word wanted against its closest word read)."""
    full = difflib.SequenceMatcher(None, have, want).ratio()
    hw, ww = have.split(), want.split()
    if not hw or not ww:
        return full
    words = sum(max(difflib.SequenceMatcher(None, h, w).ratio() for h in hw)
                for w in ww) / len(ww)
    return max(full, words)


STRONG = 0.9             # a match this good may update the saved place
CLOSE_GAP = 0.1          # two names this close: ask, never guess


def match_name(tiles, name: str) -> tuple:
    """(tile, score, close): the tile whose name matches, else None; close = the tiles
    too alike to choose between (then ask). A 2-3 letter name needs STRONG."""
    want = _norm(re.sub(r"'s\b", "", name or "")).strip("' ")
    tiles = list(tiles or [])
    if not want or not tiles:
        return None, 0.0, []
    scored = sorted(((_score(_norm(t.name), want), t) for t in tiles), key=lambda x: -x[0])
    best_s, best = scored[0]
    need = STRONG if len(want.replace(" ", "")) <= 3 else 0.75
    if best_s < need:
        return None, best_s, []
    close = [t for s, t in scored if best_s - s < CLOSE_GAP]
    if len(close) > 1:
        return None, best_s, close
    return best, best_s, []


def by_place(tiles, place) -> Tile | None:
    """The tile at a place (1 = left, -1 = the last one)."""
    tiles = list(tiles or [])
    if not tiles:
        return None
    if place == -1:
        return tiles[-1]
    if isinstance(place, int) and 1 <= place <= len(tiles):
        return tiles[place - 1]
    return None


def find(tiles, name: str = "", place: int | None = None) -> Tile | None:
    """The tile for a saved / said profile: by its name (never a guess between two
    alike), else by its place."""
    tile, _, close = match_name(tiles, name)
    if tile is not None or close:
        return tile
    return by_place(tiles, place)


# ---- more ways to read a hard page (pure: tests feed made-up pictures) ---------------------

def is_blank(gray) -> bool:
    """A picture with (almost) nothing on it: one flat colour."""
    try:
        return gray.size == 0 or float(gray.std()) < 2.0
    except Exception:
        return False


def stretch(gray):
    """Contrast stretched to the full 0-255 (2nd to 99.5th percentile), and inverted when
    the page is dark, so the text comes out dark on light (what OCR reads best)."""
    import numpy as np
    g = np.asarray(gray, np.float32)
    lo, hi = np.percentile(g, 2), np.percentile(g, 99.5)
    if hi - lo < 8:
        lo, hi = float(g.min()), float(g.max())
    span = max(1.0, hi - lo)
    out = np.clip((g - lo) * (255.0 / span), 0, 255)
    if float(np.median(g)) < 128:
        out = 255 - out
    return out.astype(np.uint8)


def half(gray):
    """Half size by averaging 2x2 blocks (very large text reads better smaller)."""
    import numpy as np
    g = np.asarray(gray, np.float32)
    h, w = (g.shape[0] // 2) * 2, (g.shape[1] // 2) * 2
    if h < 2 or w < 2:
        return None
    g = g[:h, :w]
    return ((g[0::2, 0::2] + g[1::2, 0::2] + g[0::2, 1::2] + g[1::2, 1::2]) / 4
            + 0.5).astype(np.uint8)


def variants(gray) -> list[tuple]:
    """(picture, scale) pairs to read after the plain one found nothing: scale = the
    picture's pixels per region pixel."""
    out = []
    try:
        out.append((stretch(gray), 1.0))
        small = half(gray)
        if small is not None:
            out.append((small, 0.5))
    except Exception:
        log.debug("profiles: couldn't make the extra pictures", exc_info=True)
    return out


def rescale(lines, scale: float) -> list[dict]:
    """OCR lines read on a scaled picture, back in the region's pixels."""
    if scale == 1.0:
        return list(lines or [])
    out = []
    for ln in lines or []:
        if not isinstance(ln, dict):
            continue
        ws = [[w[0]] + [int(round(v / scale)) for v in w[1:5]]
              for w in ln.get("w") or [] if isinstance(w, (list, tuple)) and len(w) >= 5]
        out.append({"t": ln.get("t", ""), "w": ws})
    return out


# ---- the real world -------------------------------------------------------------------

class Screen:
    """Brave, OCR and the mouse, for real (the helpers the flows use). Tests pass a
    fake one, or patch SCREEN."""

    def clock(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def say(self, status: str, text: str) -> None:
        from . import progress
        progress.say(status, text)

    def window(self, hwnd):
        import uiautomation as auto
        return auto.ControlFromHandle(hwnd)

    def front(self) -> int:
        return ctypes.windll.user32.GetForegroundWindow()

    def bring_up(self, win) -> bool:
        from . import browser
        return bool(browser._bring_up(win))

    def url(self, win) -> str:
        from . import browser
        try:
            u = browser.active_url(win, wait=0.3)
        except Exception:
            return ""
        return u if isinstance(u, str) else ""

    def region(self, win):
        """The whole web page's rectangle (below Brave's toolbar), or None."""
        from . import eyes
        from .netflix_flow import _page_area
        try:
            hwnd = int(win.NativeWindowHandle)
        except Exception:
            return None
        eyes._per_monitor_dpi()               # physical pixels, like the clicks
        return _page_area(win, eyes.window_rect(hwnd))

    def ocr(self, region) -> list[dict]:
        from .netflix_flow import DESKTOP
        lines = DESKTOP.ocr(region)
        self.last_stats = DESKTOP.last_stats
        return lines

    last_stats = ""

    def ocr_more(self, region, win) -> list[list[dict]]:
        """More ways to read a page the plain read found nothing on (2026-11-27: OCR read
        '' on his real Netflix picker every time while the eyes saw it): the same picture
        with its contrast stretched (dark pages inverted: dark text on light), half size
        (very large headings), and, when the screen copy is blank, the window's own
        drawing (PrintWindow). Each read comes back in pixels of `region`."""
        from . import eyes
        from .netflix_flow import DESKTOP, gray_of, picture_stats
        out = []
        try:
            gray = DESKTOP.gray(region)
        except Exception as e:
            log.info("profiles: couldn't copy the page again (%s)", e)
            return out
        if is_blank(gray):
            hwnd = _hwnd(win)
            img = eyes.capture_window(hwnd, region) if hwnd is not None else None
            if img is None:
                log.info("profiles: the page copy is blank (%s) and the window's own "
                         "drawing isn't available", picture_stats(gray))
                return out
            gray = gray_of(img)
            log.info("profiles: the page copy was blank; read the window's own drawing "
                     "(%s)", picture_stats(gray))
            try:
                out.append(DESKTOP.recognize(gray))
            except Exception as e:
                log.info("profiles: OCR of the window's drawing failed (%s)", e)
        for img, scale in variants(gray):
            try:
                out.append(rescale(DESKTOP.recognize(img), scale))
            except Exception as e:
                log.info("profiles: an extra OCR read failed (%s)", e)
        return out

    def click(self, hwnd: int, x: int, y: int, what: str) -> bool:
        from .streaming_flow import _click_at
        return _click_at(hwnd, x, y, what)


SCREEN = Screen()

_ON = False
DEFAULTS = {"auto_pick": True}      # false: never click the saved one (the old message)
_CFG: dict = dict(DEFAULTS)


def is_on() -> bool:
    return _ON


LAST_READ = ""
RETRY_S = 0.5            # a page OCR read nothing at all on: one more look this much later


def _read_page(s, win, region) -> Look:
    """One look: the plain OCR read, then (when it found neither a picker nor the site's
    menu) the screen's extra reads (Screen.ocr_more: contrast, half size, the window's
    own drawing). The first that sees something wins."""
    look = read(s.ocr(region), region)
    if look.kind or look.loaded:
        return look
    more = getattr(s, "ocr_more", None)
    if more is None:
        return look
    for lines in more(region, win):
        other = read(lines, region)
        if other.kind or other.loaded:
            log.info("profiles: an extra OCR read saw %s", other.kind or "the site's menu")
            return other
        if not look.text and other.text:
            look = other
    return look


def _look(s, win, wait_s: float = 0.0) -> Look | None:
    """OCR the page (again every LOOK_EVERY_S up to wait_s while nothing shows; a page
    with the site's own menu is loaded, so no more waiting). A page OCR read nothing at
    all on gets one more look RETRY_S later even with no wait (2026-11-27). None when it
    can't be read."""
    global LAST_READ
    end = s.clock() + wait_s
    retried = False
    while True:
        try:
            region = s.region(win)
            if region is None:
                LAST_READ = "no page area"
                log.info("profiles: no page area to read")
                return None
            look = _read_page(s, win, region)
            # What was read, for the log when the eyes see a picker OCR didn't (it never
            # spotted his real Netflix picker by 2026-11-24; the log said nothing). The
            # picture's size / brightness tell a blank copy from an unread page.
            stats = getattr(s, "last_stats", "")
            stats = f" [{stats}]" if isinstance(stats, str) and stats else ""
            LAST_READ = f"{region}{stats}: {look.text[:160]!r}"
        except Exception as e:
            LAST_READ = f"error {e}"
            log.info("profiles: couldn't read the page (%s)", e)
            return None
        if look.kind or look.loaded:
            return look
        if s.clock() >= end:
            if look.text or retried or wait_s >= RETRY_S:
                return look
            retried = True
            s.sleep(RETRY_S)
            continue
        s.sleep(LOOK_EVERY_S)


def _hwnd(win) -> int | None:
    try:
        return int(win.NativeWindowHandle)
    except Exception:
        return None


def _click_tile(site: str, win, s, tile: Tile) -> bool | str:
    """Click a profile's picture, checked: True once the page left the picker, else the
    box's message (a Kids profile, a lock, still on the picker)."""
    name = SITES[site]
    if _KIDS.search(_norm(tile.name)):
        log.info("profiles: %r on %s is a Kids profile; not clicking", tile.name, name)
        return KIDS_NOTE
    hwnd = _hwnd(win)
    if hwnd is None:
        return f"I couldn't find {name}'s window. Pick your profile there."
    if s.front() != hwnd and not s.bring_up(win):
        return f"I couldn't bring {name} up. Pick your profile there."
    s.say("Working on it", f"{name}: picking {tile.name}")
    if not s.click(hwnd, tile.point[0], tile.point[1], f"{name}'s profile {tile.name!r}"):
        return f"I couldn't click {tile.name} on {name}. Pick it there."
    end = s.clock() + LEAVE_S
    while True:
        s.sleep(LEAVE_EVERY_S)
        look = _look(s, win)
        if look is not None:
            if look.kind == "lock":
                log.info("profiles: %r on %s has a lock", tile.name, name)
                return LOCK_NOTE
            if look.kind not in ("picker", "manage") and not picker_url(site, s.url(win)):
                log.info("profiles: picked %r on %s", tile.name, name)
                return True
        if s.clock() >= end:
            log.info("profiles: %s still shows the picker after the click", name)
            return f"I clicked {tile.name}, but {name} still asks who's watching. Pick it there."


def at_picker(site: str, win=None, hwnd: int | None = None, screen=None,
              wait_s: float = LOOK_WAIT_S):
    """The flows call this on a page that may be the profile picker. None: off, or no
    picker shows (the caller goes on as before). Picked: the saved profile was clicked
    and the page moved on. PickerAsk: no default (wrap asks which). Else a message: a
    lock or PIN prompt, the profile settings, a Kids profile, a click that didn't take."""
    if not _ON or site not in SITES:
        return None
    s = screen if screen is not None else SCREEN
    try:
        if win is None and hwnd is not None:
            win = s.window(hwnd)
    except Exception:
        win = None
    if win is None:
        return None
    look = _look(s, win, wait_s)
    if look is None or not look.kind:
        return None
    if look.kind == "lock":
        return LOCK_NOTE
    if look.kind == "manage":
        return _manage_note(site)
    log.info("profiles: %s asks who's watching (%s)", SITES[site],
             ", ".join(look.names) or "no names read")
    d = STORE.get(site)
    if d is None or not _CFG.get("auto_pick", True):
        return PickerAsk(site, win, look.names)
    tile, strong = None, False
    if d["name"]:
        tile, score, close = match_name(look.tiles, d["name"])
        if close:
            return PickerAsk(site, win, look.names,
                             note=f"I see more than one profile like {d['name']} there.",
                             why="alike")
        strong = tile is not None and score >= STRONG
    if tile is None and d["place"] is not None:
        if not look.places_ok:
            # A picture without a name read, or two rows of words: counting could click
            # the wrong one.
            return PickerAsk(site, win, look.names,
                             note=f"I can't count {SITES[site]}'s profiles for sure.",
                             why="count")
        tile = by_place(look.tiles, d["place"])
    if tile is None:
        return PickerAsk(site, win, look.names,
                         note=f"I couldn't see {describe(site, d)} there.", why="unseen")
    got = _click_tile(site, win, s, tile)
    if got is not True:
        return got
    if not d["name"]:
        STORE.put(site, tile.name, d["place"])                 # learn its name
    elif strong and look.places_ok and d["place"] not in (tile.place, -1):
        STORE.put(site, d["name"], tile.place)                 # it moved: learn its place
    return Picked(site, tile.name)


def _eyes_run(job: str, hwnd: int, page_ok=None):
    from . import eyes
    return eyes.get().run(job, hwnd, page_ok=page_ok)


def eyes_pick(site: str, hwnd: int | None, page_ok=None, screen=None):
    """The eyes saw "Who's watching?" but the free OCR look didn't (2026-11-23 22:32:
    twice; the owner: "the profile thing is also not working in Netflix"). With a saved
    default the eyes click that profile's picture (~$0.001): Picked, so the request runs
    again. None saved: PickerAsk (he is asked, his answer is saved). Else a message."""
    if not _ON or site not in SITES or hwnd is None:
        return None
    s = screen if screen is not None else SCREEN
    try:
        win = s.window(hwnd)
    except Exception:
        win = None
    log.info("profiles: the eyes saw %s's picker, OCR didn't (%s)", SITES[site], LAST_READ)
    d = STORE.get(site)
    if d is None or not _CFG.get("auto_pick", True):
        return PickerAsk(site, win, [])
    if d["name"]:
        who = f'the profile named "{d["name"]}"'
    elif d["place"] == -1:
        who = "the last profile (the rightmost profile picture; \"Add Profile\" is not one)"
    else:
        who = (f"profile number {d['place']}, counting the profile pictures from the left "
               "(\"Add Profile\" is not one)")
    job = (f"This is {SITES[site]}'s \"Who's watching?\" page. The job is picking a profile: "
           f"click the picture of {who}, once. Never a Kids profile, a profile with a lock "
           "icon, \"Add Profile\", \"Manage Profiles\" or an edit (pencil) button. Answer "
           "DONE once it's clicked and the picker is gone, LOCKED if a PIN or profile lock "
           "prompt shows (never type or click on it), or STUCK if that profile isn't there.")
    s.say("Working on it", f"{SITES[site]}: picking {describe(site, d)}")
    try:
        if win is not None and s.front() != hwnd:
            s.bring_up(win)               # the eyes act only on the window in front
    except Exception:
        log.debug("profiles: couldn't bring the window up for the eyes", exc_info=True)
    try:
        res = _eyes_run(job, hwnd, page_ok)
    except Exception:
        log.exception("profiles: the eyes couldn't pick the profile")
        return f"{SITES[site]} is asking who's watching. Pick your profile, then ask me again."
    if getattr(res, "said", "") == "LOCKED":
        log.info("profiles: %s on %s has a lock (the eyes)", describe(site, d), SITES[site])
        return LOCK_NOTE
    if getattr(res, "ok", False):
        log.info("profiles: the eyes picked %s on %s", describe(site, d), SITES[site])
        return Picked(site, d["name"] or describe(site, d))
    return (f"I couldn't pick {describe(site, d)} on {SITES[site]}. Pick it there, then ask "
            "me again.")


# Addresses where the eyes never pick a profile, whatever the page shows: profile
# settings, edits, locks (a design rule).
_NO_EYES_URL = re.compile(r"(?i)manage|edit|lock|pin\b|account|settings|password")


def _eyes_ready() -> bool:
    try:
        from . import eyes
        return eyes.get() is not None
    except Exception:
        return False


def handle(site: str, win=None, hwnd: int | None = None, seen: bool = False,
           page_ok=None, wait_s: float = LOOK_WAIT_S, url: str = "", screen=None):
    """Every flow that may meet "Who's watching?" (2026-11-27: Netflix picked by hand
    three times in a day). The free OCR look first (at_picker); the paid eyes click his
    saved profile (eyes_pick) only when he has one saved and
      - the look found no picker but the caller knows one shows (seen: the eyes said
        PROFILE, the address is the picker's, OCR saw "Who's watching?" in the middle), or
      - the look saw the picker but couldn't click the saved one itself (names unread,
        places not countable, the saved name not read).
    None: off, or no picker. Picked: the request can run again. PickerAsk: nothing saved
    (wrap asks which). Else the box's message (lock, Kids, settings page...)."""
    if hwnd is None:
        hwnd = _hwnd(win)
    got = at_picker(site, win, hwnd=hwnd, screen=screen, wait_s=wait_s)   # None when off
    if not _ON or site not in SITES:
        return got
    s = screen if screen is not None else SCREEN
    saved = STORE.get(site) is not None and _CFG.get("auto_pick", True)
    want_eyes = (got is None and seen) or (isinstance(got, PickerAsk) and saved
                                           and getattr(got, "why", "") in ("count", "unseen"))
    if not want_eyes or hwnd is None:
        return got
    if not saved:
        return got if got is not None else PickerAsk(site, win, [])
    if url and _NO_EYES_URL.search(re.split(r"[?#]", url, maxsplit=1)[0]):
        log.info("profiles: not sending the eyes to %s's %r", SITES[site], url[:60])
        return got
    if not _eyes_ready():
        return got
    return eyes_pick(site, hwnd, page_ok=page_ok, screen=s)


# ---- his answer to "Which profile?" ---------------------------------------------------

_NUM = {}
for _n, _ws in {1: "1 one first 1st ek pehla pahla pehli pahli pehle",
                2: "2 two second 2nd do doosra dusra doosri dusri doosre dusre",
                3: "3 three third 3rd teen tisra teesra tisri teesri teesre",
                4: "4 four fourth 4th char chaar chautha chauthi chauthe",
                5: "5 five fifth 5th paanch panch paanchva panchva paanchvi panchvi",
                6: "6 six sixth 6th chhe chheh", 7: "7 seven seventh 7th saat",
                8: "8 eight eighth 8th aath"}.items():
    for _w in _ws.split():
        _NUM[_w] = _n
_LAST = {"last", "aakhri", "akhri", "aakhiri"}
# "to" / "too": "two" misheard, only when no profile name is that close ("Tom").
_NUM_LOOSE = {"to": 2, "too": 2}
# Words that never name a profile ("use another profile", "set it to me"): Claude decides.
_WHO_STOP = {"another", "different", "right", "main", "same", "own", "your", "me", "mine",
             "it", "new", "other", "this", "that", "his", "her", "their", "our", "myself",
             "default", "usual", "correct", "wrong", "any", "some", "which", "what"}
# "one" is no filler: "One." / "profile one" is place 1; "the second one" drops it below.
_FILLER = {"profile", "profiles", "number", "no", "the", "wala", "wali", "vala",
           "vali", "wale", "option", "please", "jarvis", "my", "a", "pick", "choose",
           "select", "use", "click", "open", "go", "with", "it's", "its", "it", "is",
           "that", "on", "for", "in", "pe", "par", "karo", "kar", "lo", "chuno", "le",
           "hai", "that's", "thats", "ok", "okay", "uh", "um", "yes", "yeah", "just",
           "and", "of", "them", "me", "from", "left", "top", "row", "ka", "ki", "ke"}
_CANCEL = re.compile(r"^(?:never ?mind|cancel|nothing|no|nope|leave it|forget it|none|"
                     r"nahi|kuch nahi|rehne do|stop|terminate)$")
_COMMAND = re.compile(r"^(?:pause|stop|close|exit|quit|turn|set|switch|mute|unmute|volume|"
                      r"next|previous|skip|go back|minimize|maximize|full ?screen|shut|"
                      r"launch|search|what|who|when|where|why|how|play|resume|type|send)\b")
_NEXT_TIME = re.compile(r"\b(?:next time|ask me|later|baad mein|no default)\b")


def _site_words_rx() -> str:
    return "|".join(_SITE_WORDS.values())


def parse_choice(text: str, names=(), site: str = ""):
    """("place", n) (-1 = the last), ("name", words as said), "" for never mind, or None
    when the words aren't an answer (they then run as a new command)."""
    from .commands import normalize
    t = normalize(text or "")
    if not t:
        return None
    if _CANCEL.match(t):
        return ""
    has_profile = bool(re.search(r"\bprofile\b", t))
    if _COMMAND.match(t) and not has_profile:
        return None
    t = re.sub(rf"\b(?:{_site_words_rx()})\b", " ", t)
    t = re.sub(r"\b(?:kar do|kar dijiye|kardo|wala profile|wali profile)\b", " ", t)
    t = re.sub(r"'s\b", "", t)
    tokens = re.findall(r"[a-z0-9']+", t)
    words = _strip_one([w for w in tokens if w not in _FILLER])
    if not words:
        return None
    if len(words) == 1 and words[0] in _NUM:
        if words[0] == "do" and set(tokens) & {"it", "this", "that"}:
            return None                                  # "do it": not Hindi "two"
        return "place", _NUM[words[0]]
    if len(words) == 1 and words[0] in _LAST:
        return "place", -1
    if len(words) > 3:
        return None
    said = " ".join(words)
    loose = _NUM_LOOSE.get(said)
    if names:
        tiles = [Tile(n, i + 1, (0, 0), (0, 0, 0, 0)) for i, n in enumerate(names)]
        tile, _, close = match_name(tiles, said)
        if tile is not None:
            return "name", tile.name
        if close:
            return "name", _as_said(text, said)          # choose() asks which of them
        from . import replypick
        got = replypick.local(text, None, list(names), strict=True)
        if got is not None and got.how != "counted":
            return "name", got.choice                    # the same name, written another way
        if loose:
            return "place", loose
        if not has_profile:
            return None
        return "name", _as_said(text, said)
    if loose:
        return "place", loose
    if set(words) & _WHO_STOP:
        return None
    return "name", _as_said(text, said)


def _strip_one(words: list[str]) -> list[str]:
    """"the second one" -> second; a lone "one" stays (place 1)."""
    return words[:-1] if len(words) > 1 and words[-1] == "one" else words


def _as_said(text: str, words: str) -> str:
    """The name in his hearing's own letters ("Arjun"), not the lower case."""
    parts = re.findall(r"[a-z0-9]+", words)
    if not parts:
        return words
    m = re.search(r"\b" + r"\W+".join(re.escape(p) for p in parts) + r"\b", text or "", re.I)
    return m.group(0) if m else words.title()


@dataclass
class Chosen:
    name: str
    place: int | None


class Retry(str):
    """Ask again (a number past the last profile, a name not on the page)."""


def choose(site: str, win, choice, screen=None):
    """His answer on the picker: click it, checked, and save it as the default. Chosen,
    Retry (ask again) or a message."""
    s = screen if screen is not None else SCREEN
    name = SITES[site]
    kind, val = choice
    if win is not None:
        try:
            s.bring_up(win)
        except Exception:
            pass
    look = _look(s, win, 1.0) if win is not None else None
    if look is not None and look.kind == "lock":
        return LOCK_NOTE
    if look is not None and look.kind == "manage":
        return _manage_note(site)
    if look is None or look.kind != "picker":
        # He picked it himself meanwhile (or the page moved on): kept for next time.
        if kind == "name":
            if _KIDS.search(_norm(val)):
                return KIDS_NOTE
            STORE.put(site, val, None)
            return Chosen(val, None)
        STORE.put(site, "", val)
        return Chosen(describe(site, {"name": "", "place": val}), val)
    if kind == "name":
        tile, _, close = match_name(look.tiles, val)
        if close:
            return Retry("Which one: " + " or ".join(t.name for t in close) + "?")
        if tile is None:
            return Retry(f"I don't see {val} on {name}. Which profile? Say its name or "
                         "number.")
    else:
        if not look.places_ok:
            seen = f" I see {', '.join(look.names)}." if look.names else ""
            return Retry(f"I can't count {name}'s profiles for sure. Say its name.{seen}")
        tile = by_place(look.tiles, val)
        if tile is None:
            n = len(look.tiles)
            return Retry(f"{name} shows {n} profile{'s' if n != 1 else ''}. Which one? Say "
                         "its name or number.")
    got = _click_tile(site, win, s, tile)
    if got is not True:
        return got
    STORE.put(site, tile.name, tile.place if look.places_ok else None)
    return Chosen(tile.name, tile.place)


def _question_text(ask: PickerAsk) -> str:
    q = f"Which {SITES[ask.site]} profile? Say its name or number."
    if ask.names:
        q += " I see " + ", ".join(ask.names) + "."
    return f"{ask.note} {q}" if ask.note else q


def _ask(site: str, run, ask: PickerAsk, left: int):
    from .tools import Confirm, Failed, Question

    def on_answer(text: str):
        choice = parse_choice(text, ask.names, site)
        if choice is None:
            return None
        if choice == "":
            return ""
        got = choose(site, ask.win, choice)
        if isinstance(got, Retry):
            return Question(str(got), on_answer)
        if not isinstance(got, Chosen):
            return got
        note = (f"I'll use {got.name} from now on. Say 'change my {SITES[site]} profile' to "
                "change it.")
        if left <= 0:
            return note
        out = settle(site, run, run(), left - 1)
        if out is None:
            return note
        if isinstance(out, Question):
            return Question(f"{note} {out.text}", out.on_answer)
        if isinstance(out, Confirm):
            return out
        if isinstance(out, Failed):
            return Failed(f"{note} {out}", out.tried, out.reason)
        return f"{note} {out}"

    return Question(_question_text(ask), on_answer)


def settle(site: str, run, out, left: int = RERUNS):
    """A flow's result: Picked -> the request again (the profile is chosen now);
    PickerAsk -> "Which profile?" whose answer picks it, saves it and runs it again."""
    while isinstance(out, Picked) and left > 0:
        left -= 1
        log.info("profiles: %s profile picked; running the request again", SITES[site])
        out = run()
    if isinstance(out, PickerAsk):
        return _ask(site, run, out, left)
    return out


def wrap(site: str, run):
    """A Plan's run that handles the picker (tools' Netflix plans, streaming_flow's)."""
    def wrapped():
        return settle(site, run, run())
    return wrapped


# ---- his words (a feature module: jarvis.extras) ------------------------------------------

ACTIONS = frozenset({"stream_profile"})

_SITE_WORDS = {
    "netflix": r"(?:netflix|net flix|netflex)",
    "prime": r"(?:amazon prime video|amazon prime|prime video|primevideo|amazon video|prime)",
    "hotstar": r"(?:jio ?hotstar|disney plus hotstar|disney\+? ?hotstar|hot star|hotstar)",
}
_DEF = r"(?:(?:my|the) )?(?:default )?"
_RX_SRC = [
    ("set", rf"^(?:set|make|change|switch|update) {_DEF}<S> profile (?:to|as|into) (?P<who>.+)$"),
    ("set", rf"^{_DEF}<S> profile (?:is|should be|will be) (?P<who>.+)$"),
    ("set", rf"^(?:always )?(?:use|pick|choose|select) (?P<who>.*?\bprofile\b.*?|"
            rf"profile .+?) (?:on|for|in) <S>(?: from now on| by default| always)?$"),
    ("set", rf"^(?:make|set) (?P<who>.+?) (?:as )?(?:my |the )?(?:default )?<S> profile$"),
    ("set", rf"^(?:make|set) (?P<who>.+?) (?:as )?(?:my |the )?default profile (?:on|for|in) "
            rf"<S>$"),
    ("set", rf"^<S> (?:pe|par|mein|me) (?P<who>.*?\bprofile\b.*?) (?:use karo|lagao|rakho|"
            rf"set karo|chuno)$"),
    ("change", rf"^(?:change|reset|switch|update|pick|choose) {_DEF}<S> profile(?: again)?$"),
    ("change", rf"^(?:change|switch) (?:the |my )?(?:default )?profile (?:on|for|in) <S>$"),
    ("clear", rf"^(?:forget|clear|unset) {_DEF}<S> profile$"),
    ("show", rf"^(?:what|which)(?:'s| is) {_DEF}<S> profile$"),
    ("show", rf"^which profile (?:do you|will you|are you going to) (?:use|pick|choose) "
             rf"(?:on|for|in) <S>$"),
    ("show", rf"^which <S> profile (?:do you|will you|are you going to) (?:use|pick|choose)$"),
]
_RX = [(op, site, re.compile(src.replace("<S>", w)))
       for op, src in _RX_SRC for site, w in _SITE_WORDS.items()]


def _who(text: str, raw: str):
    """(name, place) from the words naming the profile, else None."""
    raw = re.sub(r"\s+(?:from now on|by default|always)$", "", raw.strip())
    raw = re.sub(r"'s\b", "", raw)
    words = _strip_one([w for w in re.findall(r"[a-z0-9']+", raw)
                        if w not in {"profile", "number", "no", "the", "wala", "wali", "vala",
                                     "vali", "my", "a", "option"}])
    if not words or len(words) > 3 or set(words) & _WHO_STOP:
        return None             # "use another profile", "set it to me": Claude decides
    if len(words) == 1 and words[0] in _NUM:
        return "", _NUM[words[0]]
    if len(words) == 1 and words[0] in _LAST:
        return "", -1
    if len(words) == 1 and words[0] in _NUM_LOOSE:
        return "", _NUM_LOOSE[words[0]]
    return _as_said(text, " ".join(words)), None


def parse(text: str | None):
    """("stream_profile", {site, op, name, place}) for a whole request about the saved
    profile, else None."""
    from .commands import normalize
    t = normalize(text or "")
    if not t or "profile" not in t:
        return None
    # "Remember to always pick the third profile in Netflix" (2026-11-23 22:32) was saved
    # as a note only Claude reads, and Netflix kept asking (design note: "the thing I
    # ask it to save, it doesn't save"): the same words set the default.
    t = re.sub(r"^(?:(?:remember|note|keep in mind|yaad rakho|yaad rakhna)\s+(?:to\s+|that\s+)?|"
               r"from now on\s+|in future\s+)+", "", t).strip()
    t = re.sub(r"\s+(?:from now on|every time|each time|by default|always)$", "", t)
    if t.startswith("to "):
        t = t[3:]
    for op, site, rx in _RX:
        m = rx.match(t)
        if not m:
            continue
        args = {"site": site, "op": op, "name": "", "place": None}
        if op == "set":
            who = _who(text or "", m.group("who"))
            if who is None:
                continue
            args["name"], args["place"] = who
        return "stream_profile", args
    return None


def match(text: str, alt: str | None = None):
    """Fixed phrases before Claude. A second hearing that says a different request
    (another site or op): Claude decides."""
    got = parse(text)
    if got is None:
        return None
    if alt and alt.strip():
        other = parse(alt)
        if other is not None:
            if (got[1]["site"], got[1]["op"]) != (other[1]["site"], other[1]["op"]):
                return None
        else:
            from .extras import close_hearings
            if not close_hearings(text, alt):
                return None
    return got


def asks(text: str):
    return parse(text)


def enable(settings: dict | None = None) -> None:
    """The app turns it on (jarvis.extras.enable_all): data/profiles.json."""
    global _ON, _CFG
    _CFG = {**DEFAULTS, **(settings or {})}
    from .config import DATA_DIR
    STORE.path = Path(DATA_DIR) / "profiles.json"
    STORE.load()
    _ON = True


def disable() -> None:
    global _ON
    _ON = False


def _set(site: str, name: str, place) -> str:
    if name and _KIDS.search(_norm(name)):
        return "I don't pick Kids profiles; pick that one yourself."
    STORE.put(site, name, place)
    who = describe(site, STORE.get(site))
    return f"OK. On {SITES[site]} I'll pick {who} when it asks who's watching."


def _change(site: str):
    from .tools import Question
    now = STORE.get(site)
    q = f"Which {SITES[site]} profile should I use? Say its name or number."
    if now:
        q = f"I use {describe(site, now)} on {SITES[site]} now. " + q

    def on_answer(text: str):
        from .commands import normalize
        if _NEXT_TIME.search(normalize(text or "")):
            STORE.clear(site)
            return f"OK. Next time {SITES[site]} asks who's watching, I'll ask you."
        choice = parse_choice(text, (), site)
        if choice is None:
            return None
        if choice == "":
            return ""
        kind, val = choice
        return _set(site, val if kind == "name" else "", val if kind == "place" else None)

    return Question(q, on_answer)


def plan(name: str, args: dict | None):
    if name not in ACTIONS:
        return None
    from . import tools as T
    args = dict(args or {})
    site = str(args.get("site") or "")
    op = str(args.get("op") or "show")
    if site not in SITES:
        raise T.ToolError("Which site: Netflix, Prime Video or JioHotstar?")
    label = f"{SITES[site]}  ·  profile"
    if not _ON:
        return T.Plan(label, lambda: "Profiles aren't set up yet. Try again in a moment.")
    if op == "set":
        place = args.get("place")
        place = place if _place_ok(place) else None
        nm = " ".join(str(args.get("name") or "").split())
        if not nm and place is None:
            return T.Plan(label, lambda: _change(site))
        return T.Plan(label, lambda: _set(site, nm, place))
    if op == "clear":
        def clear():
            STORE.clear(site)
            return f"OK. Next time {SITES[site]} asks who's watching, I'll ask you."
        return T.Plan(label, clear)
    if op == "change":
        return T.Plan(label, lambda: _change(site))

    def show():
        d = STORE.get(site)
        if not d:
            return (f"No {SITES[site]} profile is saved. I'll ask you the next time it asks "
                    "who's watching.")
        return f"On {SITES[site]} I pick {describe(site, d)} when it asks who's watching."
    return T.Plan(label, show)


COMMANDS = [
    {"bucket": "videos", "action": "stream_profile",
     "say": ["set my Netflix profile to Arjun", "use profile 2 on Netflix",
             "set my Prime Video profile to Arjun", "make Arjun my default Hotstar profile"],
     "does": "Saves the profile Jarvis picks when Netflix, Prime Video or JioHotstar asks "
             "who's watching. With none saved, Jarvis asks you once and remembers it.",
     "notes": ["fixed phrase", "remembered", "Hindi works"]},
    {"bucket": "videos", "action": "stream_profile",
     "say": ["change my default Netflix profile", "change my Prime Video profile",
             "forget my Hotstar profile"],
     "does": "Asks which profile to use from now on (say 'next time' to be asked when the "
             "site asks), or forgets the saved one.",
     "notes": ["fixed phrase"]},
    {"bucket": "videos", "action": "stream_profile",
     "say": ["what's my Netflix profile", "what's my Hotstar profile"],
     "does": "Says which profile Jarvis picks on that site.",
     "notes": ["fixed phrase", "box only, never read aloud"]},
]
