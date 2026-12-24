"""Icons for the window and the shortcuts, with the Python standard library only (no Pillow).

Nova's own logo is the blue four-point star on a near-black rounded tile: the mark on the Nova page of the owner's site
and on the download page a friend types the PIN on. It is drawn here (star_pixels) and kept as suite/nova.ico, so the
window has it before anything else runs (`python -m suite.icons` writes that file again; a test compares the two).

Each part gets <id>.ico (shortcuts, the Windows Settings entry) and <id>.png (the window's cards). A part whose
suite.json names an .ico gets that file; its biggest PNG picture becomes the .png. Any other part gets a letter tile in
the same family: the first letter of its title in thin round strokes on the same near-black tile, its tint picked from
its id. Icons are made again on every install and update, so a part that adds or changes its icon shows it.
"""
from __future__ import annotations

import functools
import hashlib
import math
import struct
import zlib
from pathlib import Path

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)      # what Windows asks for between 100% and 250% scaling
PNG_SIZE = 128
LOGO_FILE = "nova.ico"
MAX_ICO = 2 << 20

# 5 x 7 letters, one string per row, "#" = ink
FONT = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
}
TILE = (0x04, 0x05, 0x09)             # --sui-black
STAR = (0x1E, 0x6C, 0xFF)             # --sui-blue
RIM = (0x28, 0x34, 0x50)              # --sui-line: keeps the dark tile visible on a dark desktop
# The star, in the 16 x 16 box of the site's own drawing: "M8 2l1.6 4.4L14 8l-4.4 1.6L8 14l-1.6-4.4L2 8l4.4-1.6z"
STAR_POINTS = ((8, 2), (9.6, 6.4), (14, 8), (9.6, 9.6), (8, 14), (6.4, 9.6), (2, 8), (6.4, 6.4))
CORNER = 3 / 16                       # the tile's corner radius, as in that drawing
# light tints on the near-black tile (each has a contrast of 7 or more)
COLOURS = ((0x86, 0xAE, 0xF8), (0x7F, 0xD6, 0xA0), (0xFF, 0xB5, 0x47), (0xFF, 0x8A, 0x70), (0xC9, 0xB4, 0xFF),
           (0xF2, 0x9A, 0xC4), (0x7F, 0xD4, 0xE6), (0xEE, 0xF2, 0xFA))


def letter_of(title: str) -> str:
    for c in (title or "").upper():
        if c in FONT:
            return c
    return "S"


def colour_of(key: str) -> tuple:
    return COLOURS[hashlib.sha256((key or "").encode("utf-8")).digest()[0] % len(COLOURS)]


def _paint(size: int, ink_at, colour: tuple) -> bytes:
    """RGBA rows, top first: the rounded near-black tile with its hairline rim, and colour wherever ink_at(x, y) says so
    (x and y in pixels), smoothed by 4 x 4 samples (3 x 3 on the big sizes)."""
    radius = size * CORNER
    rim = max(1.0, size / 64) if size >= 32 else 0.0         # too small a tile has no room for a rim
    n = 4 if size <= 64 else 3
    out = bytearray()
    for y in range(size):
        for x in range(size):
            total = [0, 0, 0]
            inside = 0
            for sy in range(n):
                for sx in range(n):
                    px, py = x + (sx + 0.5) / n, y + (sy + 0.5) / n
                    cx = min(max(px, radius), size - radius)
                    cy = min(max(py, radius), size - radius)
                    far = (px - cx) ** 2 + (py - cy) ** 2
                    if far > radius ** 2:
                        continue
                    inside += 1
                    edge = min(px, py, size - px, size - py) < rim or far > (radius - rim) ** 2 > 0
                    c = colour if ink_at(px, py) else (RIM if rim and edge else TILE)
                    for i in range(3):
                        total[i] += c[i]
            if not inside:
                out += b"\x00\x00\x00\x00"
                continue
            out += bytes((*(round(v / inside) for v in total), inside * 255 // (n * n)))
    return bytes(out)


def star_pixels(size: int) -> bytes:
    """Nova's logo at this size."""
    k = size / 16
    pts = [(x * k, y * k) for x, y in STAR_POINTS]
    edges = list(zip(pts, pts[1:] + pts[:1]))

    def ink(px, py):
        hit = False
        for (x1, y1), (x2, y2) in edges:
            if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
                hit = not hit
        return hit
    return _paint(size, ink, STAR)


def _strokes(glyph: tuple) -> list:
    """A 5 x 7 letter as round-ended lines between neighbouring dots. A diagonal is drawn only where no straight step
    joins the same two dots, so corners stay clean."""
    ink = {(x, y) for y, row in enumerate(glyph) for x, c in enumerate(row) if c == "1"}
    lines = []
    for x, y in sorted(ink):
        for dx, dy in ((1, 0), (0, 1)):
            if (x + dx, y + dy) in ink:
                lines.append(((x, y), (x + dx, y + dy)))
        for dx in (1, -1):
            if (x + dx, y + 1) in ink and (x + dx, y) not in ink and (x, y + 1) not in ink:
                lines.append(((x, y), (x + dx, y + 1)))
        if not any((x, y) in line for line in lines) and not any(
                (x + a, y + b) in ink for a in (-1, 0, 1) for b in (-1, 0, 1) if a or b):
            lines.append(((x, y), (x, y)))
    return lines


def _joined(lines: list) -> list:
    """Straight runs of steps as one line each (fewer lines to measure)."""
    left, out = set(lines), []
    for line in sorted(lines):
        if line not in left:
            continue
        left.discard(line)
        (x1, y1), (x2, y2) = line
        dx, dy = x2 - x1, y2 - y1
        while (dx or dy) and ((x2, y2), (x2 + dx, y2 + dy)) in left:
            left.discard(((x2, y2), (x2 + dx, y2 + dy)))
            x2, y2 = x2 + dx, y2 + dy
        out.append(((x1, y1), (x2, y2)))
    return out


def tile_pixels(size: int, letter: str, colour: tuple) -> bytes:
    """A letter tile: the letter in thin round strokes on the same tile as the logo. Edges are smoothed by each pixel's
    distance to them, one look per pixel: an install draws one of these for every app without its own icon."""
    cell = size * 0.50 / 6                                     # dot to dot; the letter is half the tile high
    left, top = (size - 4 * cell) / 2, (size - 6 * cell) / 2
    half = max(size * 0.034, 0.62)                             # half a stroke; never thinner than a pixel and a bit
    radius = size * CORNER
    rim = max(1.0, size / 64) if size >= 32 else 0.0
    lines = [(left + a * cell, top + b * cell, (c - a) * cell, (d - b) * cell)
             for (a, b), (c, d) in _joined(_strokes(FONT.get(letter, FONT["S"])))]
    out = bytearray()
    for y in range(size):
        py = y + 0.5
        for x in range(size):
            px = x + 0.5
            dx = max(radius - px, px - size + radius, 0.0)
            dy = max(radius - py, py - size + radius, 0.0)
            depth = radius - math.hypot(dx, dy) if dx and dy else min(px, py, size - px, size - py)   # to the tile's edge
            cover = min(1.0, max(0.0, depth + 0.5))
            if not cover:
                out += b"\x00\x00\x00\x00"
                continue
            at_rim = min(1.0, max(0.0, rim - depth + 0.5)) if rim else 0.0
            ink = 0.0
            if left - half - 1 < px < size - left + half + 1 and top - half - 1 < py < size - top + half + 1:
                near = 1e9
                for x1, y1, vx, vy in lines:
                    length = vx * vx + vy * vy
                    t = min(1.0, max(0.0, ((px - x1) * vx + (py - y1) * vy) / length)) if length else 0.0
                    near = min(near, (px - x1 - t * vx) ** 2 + (py - y1 - t * vy) ** 2)
                ink = min(1.0, max(0.0, half - math.sqrt(near) + 0.5))
            base = [t + (r - t) * at_rim for t, r in zip(TILE, RIM)]
            out += bytes((*(round(v + (c - v) * ink) for v, c in zip(base, colour)), round(cover * 255)))
    return bytes(out)


def png_bytes(size: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + rgba[y * size * 4:(y + 1) * size * 4] for y in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def ico_bytes(pngs: dict) -> bytes:
    """An .ico of PNG pictures ({size: png}); Windows Vista and later read PNG pictures at every size."""
    sizes = sorted(pngs)
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    table, body = b"", b""
    for s in sizes:
        data = pngs[s]
        table += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return head + table + body


def biggest_png(ico: bytes):
    """(size, png bytes) of the biggest PNG picture in an .ico, or None (an old-style .ico with no PNG picture)."""
    try:
        reserved, kind, count = struct.unpack("<HHH", ico[:6])
        if reserved != 0 or kind != 1 or not 0 < count <= 64:
            return None
        best = None
        for i in range(count):
            w, _h, _c, _r, _p, _b, size, off = struct.unpack("<BBBBHHII", ico[6 + 16 * i:22 + 16 * i])
            data = ico[off:off + size]
            if len(data) == size and data[:8] == b"\x89PNG\r\n\x1a\n":
                w = w or 256
                if best is None or w > best[0]:
                    best = (w, data)
        return best
    except struct.error:
        return None


@functools.lru_cache(maxsize=64)
def tile(title: str, key: str) -> tuple[bytes, bytes]:
    """(ico bytes, png bytes) of a letter tile."""
    letter, colour = letter_of(title), colour_of(key)
    pngs = {s: png_bytes(s, tile_pixels(s, letter, colour)) for s in SIZES}
    return ico_bytes(pngs), png_bytes(PNG_SIZE, tile_pixels(PNG_SIZE, letter, colour))


@functools.lru_cache(maxsize=1)
def logo() -> tuple[bytes, bytes]:
    """(ico bytes, png bytes) of Nova's logo, drawn."""
    pngs = {s: png_bytes(s, star_pixels(s)) for s in SIZES}
    return ico_bytes(pngs), pngs[PNG_SIZE]


def nova_logo() -> tuple[bytes, bytes]:
    """(ico bytes, png bytes) of Nova's logo: the file in this folder, or the same picture drawn again without it."""
    try:
        ico = (Path(__file__).resolve().parent / LOGO_FILE).read_bytes()
    except OSError:
        return logo()
    big = biggest_png(ico)
    return (ico, big[1]) if big else logo()


def _part_icon(part):
    """(ico, png) from the part's own .ico, or None when it names none (or the file is not a usable .ico)."""
    if not getattr(part, "icon", ""):
        return None
    path = Path(part.folder) / part.icon
    try:
        if path.stat().st_size > MAX_ICO:
            return None
        ico = path.read_bytes()
    except OSError:
        return None
    if ico[:4] != b"\x00\x00\x01\x00":
        return None
    big = biggest_png(ico)
    png = big[1] if big else tile(part.title, part.id)[1]
    return ico, png


def write_icons(parts: list, out_dir) -> dict:
    """Write suite.ico / suite.png and <id>.ico / <id>.png for every part. {id or "suite": {"ico", "png", "own"}}."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    made = {}

    def put(name, ico, png, own):
        (out / f"{name}.ico").write_bytes(ico)
        (out / f"{name}.png").write_bytes(png)
        made[name] = {"ico": str(out / f"{name}.ico"), "png": str(out / f"{name}.png"), "own": own}

    ico, png = nova_logo()
    put("suite", ico, png, False)
    for p in parts:
        got = _part_icon(p)
        if got:
            put(p.id, got[0], got[1], True)
        else:
            ico, png = tile(p.title, p.id)
            put(p.id, ico, png, False)
    return made


if __name__ == "__main__":
    (Path(__file__).resolve().parent / LOGO_FILE).write_bytes(logo()[0])
