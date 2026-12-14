"""Icons for the window and the shortcuts, with the Python standard library only (no Pillow).

Each part gets <id>.ico (shortcuts, the Windows Settings entry) and <id>.png (the window's cards). A part whose
suite.json names an .ico gets that file; its biggest PNG picture becomes the .png. Any other part gets a letter tile:
the first letter of its title in white on a rounded square, its colour picked from its id. Nova itself gets "S".
Icons are made again on every install and update, so a part that adds or changes its icon shows it.
"""
from __future__ import annotations

import functools
import hashlib
import struct
import zlib
from pathlib import Path

SIZES = (16, 32, 48, 256)
PNG_SIZE = 64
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
# calm, readable colours (white text on each has a contrast of 4.5 or more)
COLOURS = ((0x2F, 0x5D, 0xA8), (0x7A, 0x3E, 0x9D), (0x1F, 0x7A, 0x5C), (0xB0, 0x47, 0x1E), (0x3B, 0x4B, 0x5E),
           (0x9C, 0x2F, 0x5A), (0x23, 0x6E, 0x8C), (0x6B, 0x5A, 0x1F))


def letter_of(title: str) -> str:
    for c in (title or "").upper():
        if c in FONT:
            return c
    return "S"


def colour_of(key: str) -> tuple:
    return COLOURS[hashlib.sha256((key or "").encode("utf-8")).digest()[0] % len(COLOURS)]


def tile_pixels(size: int, letter: str, colour: tuple) -> bytes:
    """RGBA rows, top first: a rounded square in colour with the letter in white, smoothed by 4 x 4 samples."""
    glyph = FONT.get(letter, FONT["S"])
    radius = size * 0.22
    # the letter box: 5 x 7 cells, about 56% of the tile high, centred
    cell = size * 0.56 / 7
    left = (size - 5 * cell) / 2
    top = (size - 7 * cell) / 2
    out = bytearray()
    n = 4 if size <= 64 else 2
    for y in range(size):
        for x in range(size):
            inside = ink = 0
            for sy in range(n):
                for sx in range(n):
                    px, py = x + (sx + 0.5) / n, y + (sy + 0.5) / n
                    # rounded square
                    cx = min(max(px, radius), size - radius)
                    cy = min(max(py, radius), size - radius)
                    if (px - cx) ** 2 + (py - cy) ** 2 > radius ** 2:
                        continue
                    inside += 1
                    gx, gy = int((px - left) // cell), int((py - top) // cell)
                    if 0 <= gx < 5 and 0 <= gy < 7 and glyph[gy][gx] == "1":
                        ink += 1
            alpha = inside * 255 // (n * n)
            if not inside:
                out += b"\x00\x00\x00\x00"
                continue
            share = ink / inside
            r, g, b = (round(c + (255 - c) * share) for c in colour)
            out += bytes((r, g, b, alpha))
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

    ico, png = tile("Nova", "suite")
    put("suite", ico, png, False)
    for p in parts:
        got = _part_icon(p)
        if got:
            put(p.id, got[0], got[1], True)
        else:
            ico, png = tile(p.title, p.id)
            put(p.id, ico, png, False)
    return made
