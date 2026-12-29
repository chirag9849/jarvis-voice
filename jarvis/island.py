"""Draws Jarvis's box: a small island at the bottom of the screen, like the iPhone's
Dynamic Island, in the "Sui" look (design note, from the Sui brand identity on
Behance): black, electric blue to white stepped ("blocky") gradients that slide, a fine
dot grid, grain, light type with monospace labels. This draws one frame (Pillow + numpy).
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import wintext

FONTS = Path("C:/Windows/Fonts")


@lru_cache(maxsize=32)
def font(size: int, weight: str = "semibold") -> ImageFont.FreeTypeFont:
    names = {"semibold": ("seguisb.ttf", "segoeuib.ttf", "segoeui.ttf"),
             "regular": ("segoeui.ttf",), "bold": ("segoeuib.ttf", "seguisb.ttf"),
             "light": ("segoeuisl.ttf", "segoeuil.ttf", "segoeui.ttf")}[weight]
    for n in names + ("arial.ttf",):
        p = FONTS / n
        if p.exists():
            return ImageFont.truetype(str(p), max(6, size))
    return ImageFont.load_default(max(6, size))


@lru_cache(maxsize=8)
def mono_font(size: int) -> ImageFont.FreeTypeFont:
    for n in ("consola.ttf", "cour.ttf"):
        p = FONTS / n
        if p.exists():
            return ImageFont.truetype(str(p), max(6, size))
    return ImageFont.load_default(max(6, size))


@lru_cache(maxsize=8)
def symbol_font(size: int) -> ImageFont.FreeTypeFont:
    for n in ("seguisym.ttf", "seguiemj.ttf", "segoeui.ttf"):
        p = FONTS / n
        if p.exists():
            return ImageFont.truetype(str(p), max(6, size))
    return ImageFont.load_default(max(6, size))


# Open fonts for previews off Windows (Linux, macOS), where Segoe UI is missing. Only the
# preview scripts call use_open_fonts(); the app and the tests keep the fonts above.
OPEN_FONTS = {"semibold": ("Inter-SemiBold.otf", "LiberationSans-Bold.ttf", "FreeSansBold.ttf",
                           "DejaVuSans-Bold.ttf", "Arial Bold.ttf", "Helvetica.ttc"),
              "bold": ("Inter-Bold.otf", "LiberationSans-Bold.ttf", "FreeSansBold.ttf",
                       "DejaVuSans-Bold.ttf", "Arial Bold.ttf", "Helvetica.ttc"),
              "regular": ("Inter-Regular.otf", "LiberationSans-Regular.ttf", "FreeSans.ttf",
                          "DejaVuSans.ttf", "Arial.ttf", "Helvetica.ttc"),
              "light": ("Inter-Light.otf", "LiberationSans-Regular.ttf", "FreeSans.ttf",
                        "DejaVuSans.ttf", "Arial.ttf", "Helvetica.ttc"),
              "mono": ("LiberationMono-Regular.ttf", "DejaVuSansMono.ttf", "FreeMono.ttf",
                       "Menlo.ttc", "Courier New.ttf"),
              "symbol": ("DejaVuSans.ttf", "FreeSans.ttf", "Apple Symbols.ttf",
                         "Arial Unicode.ttf")}


@lru_cache(maxsize=64)
def open_font(size: int, weight: str = "regular"):
    """The first open font of that weight found in the system font folders (cached, so
    _wlen's width cache keeps working)."""
    for name in OPEN_FONTS.get(weight, OPEN_FONTS["regular"]):
        try:
            return ImageFont.truetype(name, max(6, size))
        except OSError:
            continue
    return ImageFont.load_default(max(6, size))


def use_open_fonts() -> bool:
    """Off Windows, draw with open fonts (close to Segoe UI, not exact). True if switched."""
    global font, mono_font, symbol_font
    if FONTS.exists():
        return False
    font = lambda size, weight="semibold": open_font(size, weight)      # noqa: E731
    mono_font = lambda size: open_font(size, "mono")                    # noqa: E731
    symbol_font = lambda size: open_font(size, "symbol")                # noqa: E731
    return True


@lru_cache(maxsize=20000)
def _wlen(f, text: str) -> float:
    """Width of one word in a font (cached: wrapping long text tries many widths)."""
    return f.getlength(text)


@lru_cache(maxsize=20000)
def _tlen(f, text: str) -> float:
    """The same for text that may need other fonts (Hindi, symbols; see _draw_line)."""
    return _wlen(f, text) if text.isascii() else _runs_width(text, f)


def _draw_line(d, xy: tuple, text: str, f, fill) -> None:
    """One line, each part in a font that has its letters (2026-12-25: Hindi words came out
    as empty boxes in the ordinary box; the written answers had this already)."""
    if isinstance(f, wintext.Font):               # a part already split off (_wrap_runs)
        f.draw(d, xy, text, fill)
        return
    if text.isascii():
        d.text(xy, text, font=f, fill=fill)
        return
    x, base = xy[0], xy[1] + f.getmetrics()[0]        # one baseline for every font
    for t, g in _runs(text, f):
        if isinstance(g, wintext.Font):
            g.draw(d, (x, base - g.getmetrics()[0]), t, fill)
        else:
            d.text((x, base), t, font=g, fill=fill, anchor="ls")
        x += g.getlength(t)


def _symbol_lead(line: str) -> bool:
    """Does an action line start with a sign (▶ ♫) for the symbol font? Not a letter of
    another script; an emoji only when it stands alone and that font has it."""
    if "\u2000" < line[:1] < "\u2c00":
        return line[1:2] != "\ufe0f"
    return bool(line) and _plain_sign(_PARTS.match(line).group())


def _plain_sign(part: str) -> bool:
    """A lone emoji the symbol font has (\U0001f4f8 \U0001f4c2 \U0001f50a): drawn solid by it, as before."""
    if len(part) != 1 or part < "\U0001f000":
        return False
    f = _named_font("seguisym.ttf", 16)
    return f is not None and _has(f, part)


def _not_before_mark(piece: str, n: int) -> int:
    """A break inside a long word goes before a letter, not between it and its vowel sign."""
    m = n
    while m > 1 and unicodedata.category(piece[m])[0] == "M":
        m -= 1
    return m


@dataclass
class State:
    mode: str = "idle"           # listening | thinking | done | message | answer | logo
    status: str = ""             # small label ("Listening", "Got it", "Jarvis asks")
    text: str = ""               # the main line(s)
    action: str = ""             # what will happen ("▶ Netflix · Dark")
    error: bool = False
    restricted: bool = False     # a refused request: red (design note)
    full: bool = False           # show every line (the spend answer, owner 03:52)
    level: float = 0.0           # mic level 0..1 (listening)
    dim_text: bool = False       # live words, not final yet
    extra: dict = field(default_factory=dict)


@dataclass
class Layout:
    w: int
    h: int
    lines: list
    action_lines: list
    status_y: int
    text_y: int
    action_y: int
    text_x: int
    line_h: int
    f_status: object = None      # the fonts this layout was fitted with (a step smaller
    f_text: object = None        # when the text needed it, 2026-11-18)
    f_action: object = None
    pages: int = 1               # more than 1 only as the last resort (too much text)
    page: int = 0
    status: str = ""             # the status line as drawn (adds "1/3" when paged)


# 4, not more: a springing box has a new size every frame, and after long answers 24 of each held 140 MB.
@lru_cache(maxsize=4)
def _shape(w: int, h: int, r: int):
    """Distance inside the rounded shape (px, >0 inside) and the outward edge direction
    (nx, ny) at every pixel: what the bevel, lensing and highlights are built from."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
    qx = np.abs(x - w / 2) - (w / 2 - r)
    qy = np.abs(y - h / 2) - (h / 2 - r)
    outside = (np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
               + np.minimum(np.maximum(qx, qy), 0) - r)
    gy, gx = np.gradient(outside)
    n = np.hypot(gx, gy) + 1e-6
    return -outside, gx / n, gy / n, x, y


@lru_cache(maxsize=4)
def _shadow(W: int, H: int, w: int, h: int, r: int, p: int, s: float) -> Image.Image:
    """A very soft, wide, faint shadow plus a faint closer one."""
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle((p, p + round(4 * s), p + w, p + h + round(4 * s)),
                                         r, fill=46)
    sh = sh.filter(ImageFilter.GaussianBlur(9 * s))
    near = Image.new("L", (W, H), 0)
    ImageDraw.Draw(near).rounded_rectangle((p, p + round(1 * s), p + w, p + h + round(1 * s)),
                                           r, fill=22)
    sh = Image.fromarray(np.maximum(np.asarray(sh), np.asarray(
        near.filter(ImageFilter.GaussianBlur(2 * s)))))
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(Image.new("RGBA", (W, H), (20, 18, 40, 255)), (0, 0), sh)
    return out


SUI_BLUE = np.array((30, 108, 255), np.float32)
SUI_NAVY = np.array((8, 22, 70), np.float32)
SUI_WHITE = np.array((238, 242, 250), np.float32)
SUI_BLACK = np.array((4, 5, 9), np.float32)


def _dots(w: int, h: int, step: int) -> np.ndarray:
    """The dot grid (1 on a dot), Sui's dot-matrix texture."""
    g = np.zeros((h, w), np.float32)
    g[step // 2::step, step // 2::step] = 1.0
    return g


@lru_cache(maxsize=8)
def _dot_idx(w: int, h: int, step: int):
    """Row and column of every dot of the grid (the pixels _dots() sets to 1)."""
    ys, xs = np.nonzero(_dots(w, h, step))
    return ys, xs


@lru_cache(maxsize=1)
def _noise() -> np.ndarray:
    """A sheet of grain, made once; big boxes take a shifted piece of it each frame."""
    return np.random.default_rng(7).normal(0, 5.0, (512, 2048)).astype(np.float32)


def _tile(nz: np.ndarray, h: int, w: int, oy: int, ox: int) -> np.ndarray:
    """h x w of the sheet starting at (oy, ox), wrapping round (box wider than the sheet)."""
    rows = np.arange(oy, oy + h) % nz.shape[0]
    cols = np.arange(ox, ox + w) % nz.shape[1]
    return nz[rows[:, None], cols[None, :]]


def _stepped(v: np.ndarray, steps: int) -> np.ndarray:
    """Quantise 0..1 into `steps` flat bands: the blocky gradient look."""
    return np.floor(np.clip(v, 0, 0.999) * steps) / (steps - 1)


def _sui_ramp(v: np.ndarray) -> np.ndarray:
    """black -> navy -> electric blue -> white along v (0..1)."""
    v = np.clip(v, 0, 1)[..., None]
    a = np.clip(v / 0.35, 0, 1)
    b = np.clip((v - 0.35) / 0.35, 0, 1)
    c = np.clip((v - 0.7) / 0.3, 0, 1)
    col = SUI_BLACK + (SUI_NAVY - SUI_BLACK) * a
    col = col + (SUI_BLUE - col) * b
    return col + (SUI_WHITE - col) * c


class Island:
    """Sizes in physical pixels for one screen scale `s` (1.0 = 100%, 1.25 = 125%).
    theme "sui": black, blocky blue gradients (another look overrides the hooks)."""
    MAX_LINES = 3                # lines of text at the small width; more = widen first
    SHRINK = 0.82                # the one font step when even the full screen is too small
    PAGE_S = 6.0                 # last resort: seconds each page of text stays up
    BIG_PX = 110_000             # a box bigger than this takes the cheaper drawing
    UNDER = 0                    # extra room under an answer's text, at 100%
    margin = 0                   # how much of the screen around the box a look wants to see
    STEP_WORDS = (167, 139, 250, 255)     # a step card's title
    LOGO_FPS, LOGO_N = 12, 36    # control mode's logo: redraws a second, frames in one breath
    LOGO_S = LOGO_N / LOGO_FPS

    def __new__(cls, *args, theme: str = "sui", **kwargs):
        if cls is Island and ownlook and theme == ownlook.NAME:
            cls = ownlook.Box
        return super().__new__(cls)

    def __init__(self, s: float = 1.0, max_w: int | None = None, theme: str = "sui",
                 screen_w: int | None = None, screen_h: int | None = None):
        self.s = s
        self.theme = theme if theme in THEME_NAMES else "sui"
        self.pad = round(16 * s)              # room around the island for the soft shadow
        self.h0 = round(46 * s)               # compact height
        self.logo_d = round(44 * s)           # control mode's round logo
        self._logos: dict = {}                # its frames, drawn once
        self.min_w = round(190 * s)
        self.max_w = min(round(420 * s), max_w or 10**6)     # small: wraps, not wide
        # Long text (design note: "it gets cut off ... it can even increase in
        # width ... to 90% of the screen width, and then ... in height"): up to 90% of the
        # screen's own width, then taller, up to 90% of its height.
        sw = screen_w or max_w or self.max_w
        self.wide_w = max(self.max_w, round(0.9 * sw))
        self.max_h = max(self.h0 * 2, round(0.9 * screen_h)) if screen_h else 10**6
        self.orb = round(18 * s)              # room left of the words for the mark
        self.right_extra = round(64 * s)      # room for the sliding blue blocks
        self.vpad = round(24 * s)
        self.f_status, self.f_text, self.f_action = self._fonts(1.0)
        self._cache: dict = {}       # layouts
        self.screen_h = screen_h or 1040
        self._answers: dict = {}     # answer layouts (control mode)

    def _fonts(self, k: float):
        """(status, text, action) fonts, all scaled by k (1.0 = the normal size)."""
        s = self.s * k
        return (mono_font(round(12 * s)), font(round(16 * s), "regular"),
                mono_font(round(13 * s)))

    # ---- control mode's logo (design note: the steady box took too much room) ------

    def logo(self, t: float, level: float = 0.0, opacity: float = 1.0) -> Image.Image:
        """The settled logo's frame at time t. One breath is drawn once, then repeated."""
        k, v = int(t * self.LOGO_FPS) % self.LOGO_N, min(3, round(level * 3))
        img = self._logos.get((k, v, opacity))
        if img is None:
            st, d = State("logo", level=v / 3), self.logo_d
            img = self._logos[k, v, opacity] = self.frame(st, d, d, k / self.LOGO_FPS, opacity,
                                                          lay=self.layout(st))
        return img

    def _mark_x(self, w: int) -> int:
        """How far left the mark moves so that it ends up in the middle of the round logo."""
        return min(0, w // 2 - round(25 * self.s))

    # ---- layout --------------------------------------------------------------------

    @staticmethod
    def _wrap(text: str, f, width: int) -> list[str]:
        """Every line, wrapped at word boundaries; never cut (2026-11-18). A single word
        wider than the box is broken between letters, not dropped."""
        sp = _wlen(f, " ")
        lines, cur, cur_w = [], "", 0.0
        for w in text.split():
            ww = _tlen(f, w)
            if not cur:
                cur, cur_w = w, ww
            elif cur_w + sp + ww <= width:         # word widths summed: much faster than
                cur, cur_w = cur + " " + w, cur_w + sp + ww     # measuring each line
            else:
                lines.append(cur)
                cur, cur_w = w, ww
            while cur_w > width and len(cur) > 1:
                # the longest prefix that fits: guess from the average letter, then adjust
                n = min(len(cur) - 1, max(1, int(width / (cur_w / len(cur)))))
                while n > 1 and _tlen(f, cur[:n]) > width:
                    n -= 1
                while n < len(cur) - 1 and _tlen(f, cur[:n + 1]) <= width:
                    n += 1
                n = _not_before_mark(cur, n)
                lines.append(cur[:n])
                cur = cur[n:]
                cur_w = _tlen(f, cur)
        if cur:
            lines.append(cur)
        return lines or [""]

    def _wrap_text(self, text: str, f, width: int, full: bool) -> list[str]:
        if full or "\n" in text:                  # its own line breaks kept (every message
            # since 2026-12-25: only the spend answer did, others ran into one line)
            return [x for para in text.split("\n") for x in self._wrap(para, f, width)]
        return self._wrap(text, f, width)

    def _fit(self, text: str, action: str, status: str, full: bool, k: float,
             even: bool = True):
        """Width first, then height. Returns (w, lines, alines, fonts, left, right)."""
        s = self.s
        fs, ft, fa = self._fonts(k)
        left = round(16 * s) + self.orb + round(10 * s)
        right = round(16 * s) + self.right_extra
        target = max(self.MAX_LINES, len(text.split("\n")))

        def wrapped(w: int):
            avail = w - left - right
            return (self._wrap_text(text, ft, avail, full),
                    self._wrap(action, fa, avail) if action else [])

        def ok(w: int) -> bool:
            ln, al = wrapped(w)
            return len(ln) <= target and len(al) <= 2

        w = self.max_w                            # today's size when it fits
        if not ok(w):
            if ok(self.wide_w):                   # the smallest width that fits
                lo, hi = w, self.wide_w
                while hi - lo > 4:
                    mid = (lo + hi) // 2
                    lo, hi = (lo, mid) if ok(mid) else (mid, hi)
                w = hi
            else:                                 # the widest, and taller
                w = self.wide_w
        lines, alines = wrapped(w)
        if even and 1 < len(lines) <= self.MAX_LINES:     # the same lines about equally
            lo, hi, rows = w // 2, w, (len(lines), len(alines))     # long: no lone last word
            while hi - lo > 4:
                mid = (lo + hi) // 2
                fits = tuple(map(len, wrapped(mid))) == rows
                lo, hi = (lo, mid) if fits else (mid, hi)
            lines, alines = wrapped(hi)
        status_w = _tlen(fs, status) if status else 0
        text_w = max([_tlen(ft, x) for x in lines] + [0])
        act_w = max([_tlen(fa, x) for x in alines] + [0])
        w = int(min(w, max(self.min_w, left + max(text_w, act_w, status_w) + right)))
        return w, lines, alines, (fs, ft, fa), left

    def layout(self, st: State, page: int = 0) -> Layout:
        """The box for this state. Text is never cut: it widens (to 90% of the screen),
        then gets taller; if even that is too tall, one smaller font step, and only then
        pages (Layout.pages > 1, the caller picks `page` over time)."""
        if st.mode == "answer":                   # control mode's written answers
            return self.answer_layout(st, page)
        if st.mode == "logo":
            return Layout(self.logo_d, self.logo_d, [], [], 0, 0, 0, 0, 0)
        if st.error and st.status in ("Jarvis", "Restricted"):     # say it failed, in words
            st = replace(st, status="Blocked" if st.restricted else "Couldn't do that")
        full = bool(getattr(st, "full", False))
        text = st.text or ("…" if st.mode == "listening" else "")     # "…" = waiting mark
        even = st.mode != "listening"             # live words: no reflow as they arrive
        key = (text, st.action, st.status, full, page, even)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        s = self.s
        pages = 1
        for k in (1.0, self.SHRINK):
            w, lines, alines, (fs, ft, fa), left = self._fit(text, st.action, st.status, full, k,
                                                                even)
            line_h = round(ft.size * 1.375)
            status_h = round(fs.size * 1.25) if st.status else 0
            act_h = round(fa.size * 1.3) * len(alines)
            extra = status_h + (round(3 * s) + act_h if alines else 0) + self.vpad
            rows = max(1, (self.max_h - extra) // line_h)
            if len(lines) <= rows:
                break
        shown = lines
        if len(lines) > rows:                     # last resort: pages of `rows` lines
            pages = -(-len(lines) // rows)
            page = page % pages
            shown = lines[page * rows:(page + 1) * rows]
            nl = rows
        else:
            nl = len(lines)
        label = f"{st.status}  {page + 1}/{pages}" if pages > 1 and st.status else st.status
        body = status_h + line_h * nl + (round(3 * s) + act_h if alines else 0)
        h = max(self.h0, body + self.vpad)
        top = (h - body) // 2 - round(1 * s)
        lay = Layout(w, h, shown, alines, top, top + status_h,
                     top + status_h + line_h * nl + round(3 * s), left, line_h)
        lay.f_status, lay.f_text, lay.f_action = fs, ft, fa
        lay.pages, lay.page, lay.status = pages, page, label
        if len(self._cache) > 48:
            self._cache.clear()
        self._cache[key] = lay
        return lay

    # ---- drawing ------------------------------------------------------------------------

    def radius(self, h: int) -> int:
        return round(5 * self.s)              # blocky

    # ---- written answers and questions (control mode, 2026-12-22) -------------------------

    ANSWER_CHARS = 68            # comfortable line length
    ANSWER_PART = 0.40           # an answer's box: at most this much of the screen's height
    QUESTION_PART = 0.70         # a question keeps its choices together: a bit more

    def _answer_fonts(self):
        s = self.s
        return (mono_font(round(12 * s)), font(round(16 * s), "regular"),
                font(round(16 * s), "semibold"), mono_font(round(13 * s)))

    def _cased(self, word: str) -> str:
        """A label or chip as this look writes it."""
        return word.upper()

    def _answer_inks(self, dark: bool) -> dict:
        return {"text": (244, 246, 252, 255), "dim": (176, 186, 208, 255),
                "accent": (110, 165, 255, 255), "error": SUI_RED_RGB + (255,)}

    def _thin(self, accent: tuple) -> tuple:
        """A thin card's title: its colour, lightened to show on black."""
        return tuple(min(255, c + 70) for c in accent[:3]) + (255,)

    def _label(self, d, lay: "AnswerLayout", inks: dict) -> None:
        """An answer's label: the white tag with a blue triangle."""
        fs = lay.f_status
        _sui_tag(d, lay.text_x, lay.status_y, round(fs.size * 1.4), self._cased(lay.status),
                 fs, self.s, SUI_BLUE)

    def answer_layout(self, st: State, page: int = 0) -> "AnswerLayout":
        """A written answer or question: a fixed comfortable column, bigger line spacing,
        paragraphs and lists kept, pages when it is too tall. Never cut. st.extra: text,
        choices, question, chip ("Listening"), note (hint, heard words), note_red,
        floor_w / floor_h (the box never shrinks while an answer is arriving)."""
        e = st.extra
        if e.get("card"):                         # permission, his turn, stopped
            return self._card_layout(st)
        text, choices = e.get("text", ""), tuple(e.get("choices", ()))
        chip, note = e.get("chip", ""), e.get("note", "")
        key = (text, choices, chip, note, e.get("note_red"), e.get("question"), st.status,
               e.get("floor_w", 0), e.get("floor_h", 0), page)
        hit = self._answers.get(key)
        if hit is not None:
            return hit
        s = self.s
        fs, ft, fb, fsmall = self._answer_fonts()
        left = round(16 * s) + self.orb + round(10 * s)
        right = round(16 * s)                  # Sui's blocks stay beside the label only
        sample = "the quick brown fox jumps over the lazy dog, then it rests a while. "
        column = round(_wlen(ft, sample) / len(sample) * self.ANSWER_CHARS)
        column = max(120, min(column, self.wide_w - left - right))
        line_h = round(ft.size * 1.55)
        small_h = round(fsmall.size * 1.55)
        head_h = round(fs.size * 1.3) + round(10 * s)

        blocks = parse_answer(text)
        for i, c in enumerate(choices):
            words = [w for b in parse_answer(str(c)) for w in b[2]]
            blocks.append(("num" if i else "first", f"{i + 1}.", words))
        marks = [ft.getlength(m) for _, m, _ in blocks if m]
        indent = round(max(marks) + 8 * s) if marks else 0

        rows: list = []          # (gap above, kind, marker, segments, width, plain text)
        prev = None
        for kind, mark, words in blocks:
            listed = kind != "para"
            if prev is None:
                gap = 0
            elif listed and prev != "para" and kind != "first":
                gap = round(line_h * 0.18)
            else:
                gap = round(line_h * 0.55)
            x0 = indent if listed else 0
            for j, (segs, width, plain) in enumerate(_wrap_runs(words, ft, fb, column - x0)):
                rows.append((gap if j == 0 else 0, kind, mark if j == 0 else "",
                             [(x0 + x, t, f) for x, t, f in segs], x0 + width, plain))
            prev = kind

        part = self.QUESTION_PART if e.get("question") else self.ANSWER_PART
        vpad = round(12 * s)
        under = round(self.UNDER * s)
        cap = (round(part * self.screen_h) - under - 2 * vpad - head_h - small_h
               - round(4 * s))
        cap = max(cap, 3 * line_h)
        pages_rows: list = [[]]
        y = used = 0
        for row in rows:
            need = (row[0] if pages_rows[-1] else 0) + line_h
            if y + need > cap and pages_rows[-1]:
                pages_rows.append([])
                y, need = 0, line_h
            y += need
            used = max(used, y)
            pages_rows[-1].append(row)
        pages = len(pages_rows)
        page = max(0, min(page, pages - 1))

        note_w = column
        note_rows = _wrap_runs(note.split(), fsmall, fsmall, note_w) if note else []
        head_w = (_tlen(fs, self._cased(st.status))
                  + (fsmall.getlength(chip.upper()) if chip else 0) + 60 * s + self.right_extra)
        content = max([r[4] for r in rows] + [w for _, w, _ in note_rows] + [head_w, 0])
        if pages > 1:
            content = column
        w = int(math.ceil(max(min(content, column) + left + right, round(300 * s))))
        w = max(w, min(e.get("floor_w", 0), column + left + right))

        ops: list = []           # (x, y, text, font, role)
        label_y = vpad
        y = vpad + head_h
        shown = pages_rows[page]
        for i, (gap, kind, mark, segs, _width, _plain) in enumerate(shown):
            y += gap if i else 0
            if mark:
                ops.append((left, y, mark, ft, "accent"))
            ops += [(left + x, y + _lift(ft, f), t, f, "text") for x, t, f in segs]
            y += line_h
        body_h = used if pages > 1 else y - vpad - head_h
        y = vpad + head_h + body_h
        foot = 0
        if note_rows:
            foot += round(8 * s) + small_h * len(note_rows)
        if pages > 1:
            foot += round(4 * s) + small_h
        h = max(self.h0, y + foot + vpad + under)
        h = max(h, e.get("floor_h", 0))
        counter = f"{page + 1} of {pages}" if pages > 1 else ""
        by = h - vpad - under       # the foot hangs from the bottom
        if counter:
            by -= small_h
            ops.append((w - right - fsmall.getlength(counter), by, counter, fsmall, "dim"))
            by -= round(4 * s)
        rule_y = None
        if note_rows:
            by -= small_h * len(note_rows)
            rule_y = by - round(5 * s)
            for i, (segs, _w, _p) in enumerate(note_rows):
                ops += [(left + x, by + i * small_h + _lift(fsmall, f), t, f,
                         "error" if e.get("note_red") else "dim") for x, t, f in segs]
        lay = AnswerLayout(w, h, [r[5] for r in shown], [], label_y, vpad + head_h, 0, left,
                           line_h)
        lay.f_status, lay.f_text, lay.f_action = fs, ft, fsmall
        lay.pages, lay.page, lay.status = pages, page, st.status
        lay.ops, lay.chip, lay.right = ops, chip, right
        lay.rule_y = rule_y
        lay.head_cy = label_y + round(fs.size * 0.68) + 1
        lay.words = sum(len(r[5].split()) for r in shown)
        if len(self._answers) > 32:
            self._answers.clear()
        self._answers[key] = lay
        return lay

    def _card_layout(self, st: State) -> "AnswerLayout":
        """A step waiting for "allowed", his turn to type, or "Stopped.": a title, one
        line saying exactly what (plain: no markup, never paged, never cut; long names
        wrap), how to answer, and the countdown. Money and deleting for good wear a full
        coloured band and a thick rim, so they cannot be taken for the rest."""
        e = st.extra
        kind, text, ask = e["card"], e.get("text", ""), e.get("ask", "")
        note, secs = e.get("note", ""), e.get("secs")
        key = ("card", kind, text, ask, note, e.get("note_red"), secs, e.get("frac"),
               st.status)
        hit = self._answers.get(key)
        if hit is not None:
            return hit
        s = self.s
        fs, ft, fb, fsmall = self._answer_fonts()
        ftitle = font(round((21 if kind == "stopped" else 14) * s), "bold")
        fline = font(round(17 * s), "bold")
        left, right = round(16 * s), round(16 * s)
        sample = "the quick brown fox jumps over the lazy dog, then it rests a while. "
        column = round(_wlen(ft, sample) / len(sample) * self.ANSWER_CHARS)
        column = max(120, min(column, self.wide_w - left - right))
        count = f"{secs} s" if secs is not None else ""

        parts = []                       # (gap above, rows, font, role, line height)
        for para in text.split("\n"):
            if para.strip():
                say = kind in ("money", "delete") and para.startswith("Say: ")
                parts.append((round((14 if say else 8) * s),
                              _wrap_runs(para.split(), fline, fline, column),
                              "say" if say else "text", round(fline.size * 1.45), fline))
        if ask:
            parts.append((round(12 * s), _wrap_runs(ask.split(), fb, fb, column), "ask",
                          round(fb.size * 1.5), fb))
        if note:
            parts.append((round(10 * s), _wrap_runs(note.split(), fsmall, fsmall, column),
                          "error" if e.get("note_red") else "dim",
                          round(fsmall.size * 1.55), fsmall))
        head_w = (_tlen(ftitle, st.status)
                  + (ftitle.getlength(count) + 30 * s if count else 0))
        content = max([w for p in parts for _, w, _ in p[1]] + [head_w, 260 * s])
        w = int(math.ceil(content)) + left + right

        head = round(ftitle.size * 1.3) + round(24 * s)
        ops = [(left, round(12 * s), st.status, ftitle, "title")]
        if count:
            ops.append((w - right - ftitle.getlength(count), round(12 * s), count, ftitle,
                        "title"))
        y, lines, say_box = head + round(2 * s), [], None
        for gap, rows, role, lh, base in parts:
            y += gap
            if role == "say":                     # his words stand out, tinted
                say_box = (left - round(8 * s), y - round(5 * s), w - right + round(8 * s),
                           y + lh * len(rows) + round(3 * s))
            for segs, _width, plain in rows:
                ops += [(left + x, y + _lift(base, f), t, f, role) for x, t, f in segs]
                lines.append(plain)
                y += lh
        h = max(self.h0, y + round((30 if e.get("frac") is not None else 12) * s))

        lay = AnswerLayout(w, h, lines, [], round(12 * s), head, 0, left,
                           round(fline.size * 1.45))
        lay.f_status, lay.f_text, lay.f_action = fs, ft, fsmall
        lay.status, lay.ops, lay.right = st.status, ops, right
        lay.head_cy, lay.words = head // 2, sum(len(x.split()) for x in lines)
        lay.accent, lay.band_h = CARD_COLOURS[kind], head
        lay.band = kind in ("money", "delete")
        lay.frac, lay.say_box = e.get("frac"), say_box
        if len(self._answers) > 32:
            self._answers.clear()
        self._answers[key] = lay
        return lay

    def _card_image(self, lay: "AnswerLayout", w: int, h: int, dark: bool) -> Image.Image:
        """The card's band, rim, words and countdown bar, inside the box's shape."""
        s, r = self.s, self.radius(h)
        accent = lay.accent + (255,)
        inks = self._answer_inks(dark)
        text_c, dim_c, red = inks["text"], inks["dim"], inks["error"]
        # a title on the band is white, except on amber, where black reads better
        light_accent = sum(a * b for a, b in zip(lay.accent, (0.3, 0.59, 0.11))) > 140
        title = ((20, 16, 4, 255) if light_accent else (255, 255, 255, 255)) if lay.band \
            else accent
        if not lay.band and lay.accent == CARD_COLOURS["stopped"]:
            title = text_c
        elif not lay.band:
            title = self._thin(accent)
        if not lay.band and lay.accent == CARD_COLOURS["step"]:      # violet words
            title = self.STEP_WORDS
        cols = {"text": text_c, "say": text_c, "ask": text_c, "dim": dim_c, "error": red, "title": title}
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if lay.band:
            d.rectangle((0, 0, w, min(h, lay.band_h)), fill=accent)
        if lay.say_box:
            d.rounded_rectangle(lay.say_box, round(8 * s), fill=lay.accent + (60,),
                                outline=accent, width=max(1, round(2 * s)))
        for x, y, text, f, role in lay.ops:
            _draw_line(d, (x, y), text, f, cols[role])
        if lay.frac is not None:                      # the quiet countdown, inside the rim
            bh, x0, x1 = max(3, round(6 * s)), lay.text_x, w - lay.right
            y = h - round(12 * s) - bh
            d.rectangle((x0, y, x1, y + bh), fill=accent[:3] + (60,))
            d.rectangle((x0, y, x0 + round((x1 - x0) * max(0.0, min(1.0, lay.frac))),
                         y + bh), fill=accent)
        shape = Image.new("L", (w, h), 0)
        ImageDraw.Draw(shape).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255)
        img.putalpha(Image.fromarray(np.minimum(np.asarray(img.getchannel("A")),
                                                np.asarray(shape))))
        ImageDraw.Draw(img).rounded_rectangle(
            (0, 0, w - 1, h - 1), r, outline=accent,
            width=max(2, round((4 if lay.band else 2) * s)))
        return img

    def _answer_text(self, out: Image.Image, x0: int, y0: int, w: int, h: int,
                     lay: "AnswerLayout", dark: bool) -> None:
        """Label, state chip, the answer and its foot. Anchored to the box's top, so a
        growing answer rides up smoothly and new lines appear underneath. Drawn once per
        layout (a long answer is many words; frames come 24 times a second)."""
        if lay.accent is not None:
            out.alpha_composite(self._card_image(lay, w, h, dark), (x0, y0))
            return
        key = (id(lay), dark, lay.w, lay.h)
        cached = getattr(self, "_answer_img", None)
        if cached is None or cached[0] != key or cached[2] is not lay:
            s = self.s
            cols = self._answer_inks(dark)
            img = Image.new("RGBA", (lay.w, lay.h), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            fsmall = lay.f_action
            self._label(d, lay, cols)
            if lay.chip:                           # listening / working, beside the label
                word = self._cased(lay.chip)
                cx = lay.w - lay.right - self.right_extra - fsmall.getlength(word)
                d.text((cx, lay.status_y), word, font=fsmall, fill=cols["dim"])
                r, cy = 3.2 * s, lay.status_y + fsmall.size * 0.68
                d.ellipse((cx - 3 * r - 2 * s, cy - r, cx - r - 2 * s, cy + r),
                          fill=cols["accent"])
            if lay.rule_y is not None:
                d.line((lay.text_x, lay.rule_y, lay.w - lay.right, lay.rule_y),
                       fill=cols["dim"][:3] + (60,), width=max(1, round(s)))
            for x, y, text, f, role in lay.ops:
                _draw_line(d, (x, y), text, f, cols[role])
            self._answer_img = cached = (key, img, lay)
        clip = Image.new("RGBA", (w, h), (0, 0, 0, 0))   # inside the box while it springs
        clip.paste(cached[1], (0, 0))
        out.alpha_composite(clip, (x0, y0))

    # ---- the box ------------------------------------------------------------------------

    def frame(self, st: State, w: int, h: int, t: float, opacity: float = 1.0,
              shimmer: float = -1.0, lay: Layout | None = None,
              backdrop: Image.Image | None = None,
              dark_text: bool | None = None) -> Image.Image:
        """One frame of a w x h island (may differ from the layout while it springs) at
        time t (s). shimmer 0..1: a light sweep (a result arrived). The frame is
        (w + 2 pad) x (h + 2 pad); the island sits at (pad, pad). backdrop, dark_text: for
        a look that shows what's behind it; this one is solid."""
        s, p = self.s, self.pad
        logo = st.mode == "logo"
        r = h // 2 if logo else self.radius(h)
        W, H = w + 2 * p, h + 2 * p
        out = _shadow(W, H, w, h, r, p, s).copy()
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        col = np.broadcast_to(SUI_BLACK, (h, w, 3)).copy()
        # Sliding blocks on the right: rows of stepped black -> blue -> white gradients,
        # each row sliding at its own speed (the Sui header animation), fading out
        # towards the text so the words sit on black.
        # Rows stay about the same height in a tall box (more rows), and only the strip
        # the blocks live in is computed: a wide box was 10x slower (2026-11-18).
        # A written answer is read for a while: the blocks stay up beside its label.
        card = isinstance(lay, AnswerLayout) and lay.accent is not None
        band = (0 if card or logo or st.error else min(h, lay.text_y - round(5 * s)) if isinstance(lay, AnswerLayout)
                else h)
        rows = max(4, round(band / (self.h0 * 0.3))) if band else 0
        row_h = band / max(1, rows)
        bx0 = w - self.right_extra - round(18 * s)
        xs = max(0, int(bx0))
        xx = x[0:1, xs:]                          # one row: the maths is along x only
        fade = np.clip((xx - bx0) / (self.right_extra * 0.9), 0, 1)
        gap = max(1, round(1 * s))
        level = st.level if st.mode == "listening" else 0.35
        strip = col[:, xs:]
        for i in range(rows):
            ya = math.ceil(i * row_h)                # the rows y with i*row_h <= y < end
            yb = min(band, math.ceil((i + 1) * row_h - gap))
            if yb <= ya:
                continue
            speed = (0.35, -0.5, 0.25, -0.3)[i % 4]
            phase = (xx / (w * 0.5) + t * speed + i * 0.37) % 1.0
            v = np.abs(np.sin(math.pi * phase)) * (0.55 + 0.6 * level)
            v = _stepped(v, 7) * fade
            strip[ya:yb] = _sui_ramp(v)              # the same colours on every row of a band
        col[:, xs:] = strip
        # The dot grid, with a few dots lit by a slow travelling light.
        step = max(4, round(5 * s))
        # Only the dots (1 pixel in ~25) change, and the glow depends on x alone: a wide
        # box did this over every pixel (2026-11-18). Same picture as before.
        dy_, dx_ = _dot_idx(w, h, step)
        glow = 0.16 + 0.5 * np.exp(-((dx_.astype(np.float32) / w)
                                     - (0.5 + 0.45 * math.sin(t * 0.5))) ** 2 / 0.12 ** 2)
        k = (glow * 0.55)[:, None]
        col[dy_, dx_] += (SUI_WHITE - col[dy_, dx_]) * k
        # A light streak across when a result arrives (their diagonal light lines).
        if 0.0 <= shimmer <= 1.0:
            band = (x + y * 0.8) / (w + h * 0.8)
            streak = np.exp(-((band - (shimmer * 1.4 - 0.2)) / 0.025) ** 2) * 0.6
            col += (SUI_BLUE - col) * streak[..., None]
        # Grain.
        if w * h > self.BIG_PX:                   # big box: a cached noise sheet, shifted
            nz = _noise()
            ox, oy = int(t * 24 * 37) % nz.shape[1], int(t * 24 * 11) % nz.shape[0]
            col += _tile(nz, h, w, oy, ox)[..., None]
        else:
            rng = np.random.default_rng(int(t * 24) % 997)
            col += rng.normal(0, 5.0, (h, w, 1)).astype(np.float32)
        col = np.clip(col, 0, 255)
        body = Image.fromarray(np.concatenate([col, np.full((h, w, 1), 250, np.float32)], 2)
                               .astype(np.uint8), "RGBA")
        d = ImageDraw.Draw(body)
        d.rounded_rectangle((0, 0, w - 1, h - 1), r, outline=(_sui_warn(st) if st.error else (40, 52, 80)) + (255,),
                            width=max(1, round((2 if st.error else 1) * s)))
        if w * h > self.BIG_PX:                   # big box: edge from the cached distance map
            cover = np.clip(_shape(w, h, r)[0] + 0.5, 0.0, 1.0)
            a = np.asarray(body.getchannel("A"), np.float32) * cover
        else:
            mask = Image.new("L", (w * 3, h * 3), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 3 - 1, h * 3 - 1), r * 3,
                                                   fill=255)
            mask = mask.resize((w, h), Image.LANCZOS)
            a = np.asarray(body.getchannel("A"), np.float32) * np.asarray(mask, np.float32) / 255
        body.putalpha(Image.fromarray(a.astype(np.uint8)))
        out.alpha_composite(body, (p, p))
        if logo:
            self._sui_meter(out, st, p + self._mark_x(w), p, h, t)
        elif isinstance(lay, AnswerLayout) and lay.accent is not None:
            self._answer_text(out, p, p, w, h, lay, False)
        elif isinstance(lay, AnswerLayout):
            self._sui_meter(out, st, p, p, min(h, 2 * lay.head_cy), t)
            self._answer_text(out, p, p, w, h, lay, False)
        else:
            self._sui_meter(out, st, p, p, h, t)
            self._sui_text(out, st, p, p, w, h, lay)
        if opacity < 1.0:
            al = np.asarray(out.getchannel("A"), np.float32) * max(0.0, opacity)
            out.putalpha(Image.fromarray(al.astype(np.uint8)))
        self.last_luminance = 0.1
        return out

    def _sui_meter(self, out, st, x0, y0, h, t) -> None:
        """Four stepped bars where the orb is: they rise with the voice while listening,
        run while thinking, rest when done."""
        s = self.s
        if st.error:
            _error_icon(out, st, x0 + round(16 * s) + 8 * s, y0 + h / 2, s,
                        _sui_warn(st) + (255,))
            return
        n, bw, gap = 4, max(2, round(3 * s)), max(1, round(2 * s))
        full = round(min(h, round(self.h0 * 1.6)) * 0.5)    # not tall in a tall box
        cx = x0 + round(16 * s)
        base = y0 + h // 2 + full // 2
        im = Image.new("RGBA", out.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for i in range(n):
            if st.mode == "listening":
                v = 0.25 + 0.75 * min(1.0, st.level * 1.6) * (0.6 + 0.4 * math.sin(t * 9 + i * 1.7))
            elif st.mode == "thinking":
                v = 0.3 + 0.6 * (0.5 + 0.5 * math.sin(t * 7 - i * 0.9))
            elif st.mode == "logo":           # breathing, a little higher while he speaks
                v = min(1.0, 0.72 + 0.22 * math.sin(2 * math.pi * t / self.LOGO_S - i * 0.9)
                        + 0.4 * st.level)
            else:
                v = (0.45, 0.8, 0.6, 0.35)[i]
            steps = max(1, round(v * 6))
            seg = full / 6
            for k in range(steps):
                c = _sui_ramp(np.array((k + 1) / 6.0, np.float32))
                colr = tuple(int(z) for z in c) + (255,)
                x = cx + i * (bw + gap)
                d.rectangle((x, base - (k + 1) * seg + 1, x + bw - 1, base - k * seg), fill=colr)
        out.alpha_composite(im)

    def _sui_text(self, out, st, x0, y0, w, h, lay) -> None:
        s = self.s
        lay = lay or self.layout(st)
        clip = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(clip)
        dy = (h - lay.h) // 2
        f_status, f_text, f_action = lay.f_status or self.f_status, lay.f_text or self.f_text, \
            lay.f_action or self.f_action
        if st.status:
            # The white tag with a blue triangle, like "▲ $25.14M".
            label = (lay.status or st.status).upper()
            tx, ty = lay.text_x, lay.status_y + dy
            _sui_tag(d, tx, ty, round(f_status.size * 1.3), label, f_status, s,
                     _sui_warn(st) if st.error else SUI_BLUE)
        col = (176, 186, 208, 255) if st.dim_text else (
            _sui_warn(st) + (255,) if st.error else (244, 246, 252, 255))
        for i, line in enumerate(lay.lines):
            _draw_line(d, (lay.text_x, lay.text_y + dy + i * lay.line_h + round(2 * s)), line,
                       f_text, col)
        for i, line in enumerate(lay.action_lines):
            yy = lay.action_y + dy + i * round(f_action.size * 1.3) + round(2 * s)
            x = lay.text_x
            sym = line[:1]
            if _symbol_lead(line):
                f_sym = symbol_font(f_action.size)
                d.text((x, yy), sym, font=f_sym, fill=(90, 150, 255, 255))
                x += round(f_sym.getlength(sym))
                line = line[1:]
            _draw_line(d, (x, yy), line.upper(), f_action, (174, 184, 204, 255))
        out.alpha_composite(clip, (x0, y0))


@dataclass
class AnswerLayout(Layout):
    ops: list = field(default_factory=list)      # (x, y, text, font, role) to draw
    chip: str = ""
    right: int = 0
    rule_y: int | None = None
    head_cy: int = 0
    words: int = 0                               # words on this page (reading time)
    accent: tuple | None = None                  # a card's colour (None: an answer)
    band: bool = False                           # money, deleting for good
    band_h: int = 0
    frac: float | None = None                    # countdown left, 0..1
    say_box: tuple | None = None                 # behind the words he has to say


CARD_COLOURS = {"step": (112, 80, 232), "money": (232, 160, 0), "delete": (206, 32, 40),
                "stopped": (60, 66, 82), "expired": (96, 100, 112)}


_ITEM = re.compile(r"^(?:(\d{1,2})[.)]|([-*\u2022]))\s+(.*)$")


def parse_answer(text: str) -> list:
    """[(kind, marker, words)]: kind "para", "num" or "bullet"; words are lists of
    (piece, bold). Each written line is a paragraph or a list item; **bold** is kept,
    other markup is plain."""
    blocks = []
    for raw in str(text).replace("\r", "").split("\n"):
        line = re.sub(r"^#{1,6}\s+", "", raw.strip()).replace("`", "")
        line = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", line)
        if not line:
            continue
        kind, mark = "para", ""
        m = _ITEM.match(line)
        if m:
            kind = "num" if m.group(1) else "bullet"
            mark = f"{m.group(1)}." if m.group(1) else "\u2022"
            line = m.group(3)
        if line.endswith("*") and not line.endswith("**") and line.count("**") % 2:
            line = line[:-1]                      # half of a closing ** still arriving
        words, word, bold = [], [], False
        for part in re.split(r"(\*\*|\s+)", line):
            if not part:
                continue
            if part == "**":
                bold = not bold
            elif part.isspace():
                if word:
                    words.append(word)
                    word = []
            else:
                word.append((part, bold))
        if word:
            words.append(word)
        if words:
            blocks.append((kind, mark, words))
    return blocks


# Segoe UI has no Hindi (and Pillow picks no fallback by itself): the first of these that
# has the letter draws it. Windows ships Nirmala UI; the rest are for previews and tests.
_DEVANAGARI = ("Nirmala.ttc", "Nirmala.ttf", "mangal.ttf", "NotoSansDevanagari-Regular.ttf",
               "Lohit-Devanagari.ttf", "FreeSans.ttf", "FreeSerif.ttf")
_OTHER_FONTS = ("seguisym.ttf", "segoeui.ttf", "seguiemj.ttf", "Nirmala.ttc", "DejaVuSans.ttf",
                "FreeSans.ttf", "FreeSerif.ttf")


@lru_cache(maxsize=64)
def _named_font(name: str, size: int):
    for p in (str(FONTS / name), name):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return None


@lru_cache(maxsize=20000)
def _has(f, ch: str) -> bool:
    """Does the font draw this letter (and not its "missing" box)?"""
    if isinstance(f, wintext.Font):
        return f.has(ch)
    try:
        a, b = f.getmask(ch), f.getmask("\uffff")
        return (a.size, bytes(a)) != (b.size, bytes(b))
    except Exception:
        return True


# Which of Windows' fonts has a script, drawn by Windows' shaper (jarvis.wintext). Han
# characters are Chinese and Japanese both: Japanese shapes when the text has kana.
_RTL = "\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc"
_EMOJI = "\U0001f000-\U0001faff"
_KANA = re.compile("[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_FACES = tuple((re.compile(f"[{chars}]"), face) for chars, face in (
    (_RTL, "Segoe UI"),
    ("\u0900-\u0dff", "Nirmala UI"),
    ("\u0e00-\u0eff", "Leelawadee UI"),
    ("\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff", "Malgun Gothic"),
    ("\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f", "Yu Gothic UI"),
    ("\u2e80-\u303f\u3100-\u312f\u3190-\u31ef\u3200-\u9fff\uf900-\ufaff\uff00-\uffef",
     "Microsoft YaHei UI"),
    ("\U00020000-\U0003ffff", "SimSun-ExtB"),
    (_EMOJI, "Segoe UI Emoji")))
# A right-to-left phrase (spaces and digits inside it too, so Windows orders its words),
# or one emoji with what belongs to it, or else one character.
_PARTS = re.compile(
    f"(?P<rtl>[{_RTL}](?:(?:[{_RTL}]|[^\\w{_EMOJI}]|[\\d_])*[{_RTL}])?)"
    f"|(?P<emoji>(?:[{_EMOJI}]|[\u2300-\u2bff](?=\ufe0f))"
    f"(?:\ufe0f|\u20e3|[\U0001f3fb-\U0001f3ff\U0001f1e6-\U0001f1ff]|\u200d.\ufe0f?)*)"
    f"|.", re.S)


def _win_font(face: str, f):
    """The Windows font of that name at f's size and weight, or None."""
    if isinstance(f, wintext.Font):
        weight = f.weight
    else:
        style = f.getname()[1] or ""
        weight = (600 if "Semibold" in style else 700 if "Bold" in style
                  else 300 if "light" in style.lower() else 400)
    return wintext.font(face, f.size, weight)


def _font_for(ch: str, f, kana: bool = False):
    if ord(ch) >= 0x590:
        for chars, face in _FACES:
            if chars.match(ch):
                if kana and face == "Microsoft YaHei UI":
                    face = "Yu Gothic UI"
                other = _win_font(face, f)
                if other is not None:
                    return other
                break                             # not Windows: the files below
    hindi = "\u0900" <= ch <= "\u097f" or ch in "\u200c\u200d"
    if not hindi and (ord(ch) < 0x250 or _has(f, ch)):
        return f
    for name in _DEVANAGARI if hindi else _OTHER_FONTS:
        other = _named_font(name, f.size)
        if other is not None and (ch in "\u200c\u200d" or _has(other, ch)):
            return other
    return f


@lru_cache(maxsize=1)
def _shapes_hindi() -> bool:
    from PIL import features
    return bool(features.check("raqm"))


def _visual(text: str) -> str:
    """Without the text shaper (common on Windows) Pillow draws the short "i" sign after
    its consonant, where it must come before it: move it by hand."""
    if _shapes_hindi() or "\u093f" not in text:
        return text
    cons = "[\u0915-\u0939\u0958-\u095f]\u093c?"
    return re.sub(f"((?:{cons}\u094d)*{cons})\u093f", "\u093f\\1", text)


def _runs(piece: str, f) -> list:
    """[(text, font)]: the piece split where another font has to draw it."""
    out: list = []
    kana = bool(_KANA.search(piece))
    for m in _PARTS.finditer(piece):
        part = m.group()
        if out and part in ("\u200c", "\u200d", "\ufe0e", "\ufe0f"):
            g = out[-1][1]                        # joiners stay with their letter
        elif m.lastgroup == "emoji" and _plain_sign(part):
            g = _named_font("seguisym.ttf", f.size)
        elif m.lastgroup == "emoji":
            g = _win_font("Segoe UI Emoji", f) or _font_for(part[0], f)
        else:
            g = _font_for(part[0], f, kana)
        if out and out[-1][1] is g:
            out[-1][0] += part
        else:
            out.append([part, g])
    return [(t if isinstance(g, wintext.Font) else _visual(t), g) for t, g in out]


def _lift(base, f) -> int:
    """How far down a part in font f must start to share base's baseline."""
    return 0 if f is base else base.getmetrics()[0] - f.getmetrics()[0]


def _right_to_left(segs: list) -> list:
    """A line's words are placed left to right. Arabic or Hebrew words next to each other
    (with the signs and numbers between them) swap places, to read right to left."""
    rtl = re.compile(f"[{_RTL}]")
    latin = re.compile("[A-Za-z]")
    out = list(segs)
    i = 0
    while i < len(out):
        if not rtl.search(out[i][1]):
            i += 1
            continue
        end = j = i
        while j + 1 < len(out) and not latin.search(out[j + 1][1]):
            j += 1
            if rtl.search(out[j][1]):
                end = j
        if end > i:
            left, right = out[i][0], out[end][0] + out[end][2].getlength(out[end][1])
            out[i:end + 1] = [(left + right - x - f.getlength(t), t, f)
                              for x, t, f in out[i:end + 1]]
        i = end + 1
    return out


def _runs_width(piece: str, f) -> float:
    return sum(g.getlength(t) for t, g in _runs(piece, f))


def _wrap_runs(words: list, f, bold_f, width: int) -> list:
    """Lines as ([(x, text, font)], width, plain text). Words are strings or lists of
    (piece, bold). A word wider than the line (a web address) is broken after / ? & = . -
    where it can be, else between letters; nothing is dropped."""
    space = _wlen(f, " ")
    lines: list = []
    segs, x, plain = [], 0.0, ""

    def flush():
        nonlocal segs, x, plain
        if segs:
            lines.append((_right_to_left(segs), x, plain))
        segs, x, plain = [], 0.0, ""

    for word in words:
        if isinstance(word, str):
            word = [(word, False)]
        parts = [(t, g) for piece, b in word for t, g in _runs(piece, bold_f if b else f)]
        total = sum(_wlen(g, t) for t, g in parts)
        raw = "".join(p for p, _ in word)
        if segs and x + space + total > width:
            flush()
        if segs:
            x += space
            plain += " "
        if total <= width:
            for t, g in parts:
                segs.append((x, t, g))
                x += _wlen(g, t)
            plain += raw
            continue
        for piece, b in word:                     # too long for any line
            base = bold_f if b else f
            while piece:
                n = len(piece)
                if x + _runs_width(piece, base) > width:     # the longest start that fits
                    lo, n = 1, len(piece) - 1
                    while lo < n:
                        mid = (lo + n + 1) // 2
                        if x + _runs_width(piece[:mid], base) <= width:
                            lo = mid
                        else:
                            n = mid - 1
                    n = max(1, n)
                if n < len(piece):
                    cut = max(piece.rfind(c, 0, n) for c in "/?&=.-_#")
                    if cut >= n // 2:
                        n = cut + 1
                    else:
                        n = _not_before_mark(piece, n)
                for t, g in _runs(piece[:n], base):
                    segs.append((x, t, g))
                    x += g.getlength(t)
                plain += piece[:n]
                piece = piece[n:]
                if piece:
                    flush()
    flush()
    return lines


SUI_WARN_RGB = (255, 112, 80)
SUI_RED_RGB = (255, 72, 72)


def _error_icon(out, st: State, cx: float, cy: float, s: float, colour: tuple) -> None:
    """16px at 100%: a no-entry sign for a refusal, a warning triangle for a failure."""
    n = round(16 * s)
    k = 4
    N = n * k
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    white = (255, 255, 255, 255)
    if getattr(st, "restricted", False):
        d.ellipse((0, 0, N - 1, N - 1), fill=colour)
        d.rectangle((N * .2, N * .42, N * .8, N * .58), fill=white)
    else:
        d.polygon([(N / 2, 0), (N - 1, N * .92), (0, N * .92)], fill=colour)
        d.rectangle((N * .44, N * .32, N * .56, N * .62), fill=white)
        d.rectangle((N * .44, N * .70, N * .56, N * .82), fill=white)
    out.alpha_composite(im.resize((n, n), Image.LANCZOS), (round(cx - n / 2), round(cy - n / 2)))


def _sui_warn(st: State) -> tuple:
    return SUI_RED_RGB if getattr(st, "restricted", False) else SUI_WARN_RGB


def _sui_tag(d, x: int, y: int, h: int, label: str, f, s: float, mark) -> None:
    """The Sui label: a white tag, a triangle and the words. Triangle and capitals are
    centred top to bottom, with the same room left of the triangle as right of the words."""
    pad = gap = tri = round(3 * s)
    _, cap_top, _, cap_bottom = f.getbbox("H")
    left, _, right, _ = f.getbbox(label)
    if not label.isascii():                       # drawn in other fonts (see _draw_line)
        right = round(_tlen(f, label))
    words_x = x + pad + 2 * tri + 1 + gap - left
    rows = h + 1                                  # a rectangle includes its last row
    d.rectangle((x, y, words_x + right - 1 + pad, y + h), fill=(240, 243, 250, 255))
    tx, ty = x + pad, y + (rows - 2 * tri - 1) // 2
    d.polygon([(tx, ty + 2 * tri), (tx + 2 * tri, ty + 2 * tri), (tx + tri, ty)],
              fill=tuple(int(c) for c in mark) + (255,))
    _draw_line(d, (words_x, y + (rows - (cap_bottom - cap_top)) // 2 - cap_top), label, f,
               (8, 10, 16, 255))


def spring(x: float, v: float, target: float, dt: float, stiffness: float = 260.0,
           damping: float = 22.0) -> tuple[float, float]:
    """One step of a damped spring (a slight overshoot, like the island's morph)."""
    a = stiffness * (target - x) - damping * v
    v += a * dt
    return x + v * dt, v


DOTS_W, DOTS_H = 46, 20          # the "..." pill at 100% scaling, pixels
DOTS_HZ = 1.4                    # pulses a second


def dots_pill(s: float = 1.0, theme: str = "sui", t: float = 0.0,
              opacity: float = 1.0) -> Image.Image:
    """The small "..." pill shown on the other screens while the island is up (owner
    2026-11-28: "a very small triple-dot thing on the other monitors ... to just signify
    that Jarvis has started noting things down"). Three dots that brighten in turn."""
    k = 3                                         # drawn 3x larger, then scaled down
    w, h = max(24, round(DOTS_W * s)), max(10, round(DOTS_H * s))
    W, H = w * k, h * k
    body, edge, dot, body_a = (4, 5, 9), (46, 60, 92), tuple(int(c) for c in SUI_BLUE), 235
    if ownlook and theme == ownlook.NAME:
        body, edge, dot, body_a = ownlook.DOTS
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=H // 2, fill=body + (body_a,),
                        outline=edge + (body_a,), width=max(1, k))
    r = H * 0.13
    for i in range(3):
        phase = (t * DOTS_HZ - i * 0.18) % 1.0
        glow = math.sin(math.pi * phase) ** 2 if phase < 0.5 else 0.0
        a = 0.35 + 0.65 * glow                    # dim to full, one dot after another
        col = tuple(round(b * (1 - a) + c * a) for b, c in zip(body, dot))
        cx, cy = W / 2 + (i - 1) * H * 0.48, H / 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col + (255,))
    img = img.resize((w, h), Image.LANCZOS)
    if opacity < 1.0:
        arr = np.asarray(img).copy()
        arr[..., 3] = (arr[..., 3].astype(np.float32) * max(0.0, opacity)).astype(np.uint8)
        img = Image.fromarray(arr, "RGBA")
    return img


# A second look may sit in a file beside this one; not every copy of the code has it.
ownlook = None
if Path(__file__).with_name("ownlook.py").exists():
    from . import ownlook
THEME_NAMES = ("sui", ownlook.NAME) if ownlook else ("sui",)
