"""Jarvis's desktop icon, in the Sui theme's look (design note: "give it a nice logo
in my desktop home. Similar to the theme that I gave you second ... keep it very minimal").

    python scripts/make_logo.py              previews of the options -> previews/logo_*.png
    python scripts/make_logo.py --apply b    assets/jarvis.ico + the "Jarvis" desktop
                                             shortcut uses it

Colours are the island's Sui colours (jarvis.island): black, navy, electric blue, white.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jarvis.island import SUI_BLACK, SUI_BLUE, SUI_NAVY, SUI_WHITE, _sui_ramp  # noqa: E402

N = 1024                                   # drawn big, scaled down for each icon size
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
BLACK = tuple(int(c) for c in SUI_BLACK)
BLUE = tuple(int(c) for c in SUI_BLUE)
WHITE = tuple(int(c) for c in SUI_WHITE)
NAVY = tuple(int(c) for c in SUI_NAVY)


def ramp(v: float) -> tuple[int, int, int]:
    return tuple(int(c) for c in _sui_ramp(np.array(v, np.float32)))


def tile(dots: bool = True) -> Image.Image:
    """The black rounded square every option sits on, with a faint dot grid."""
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((40, 40, N - 41, N - 41), radius=200, fill=BLACK + (255,),
                        outline=(40, 52, 80, 255), width=10)
    if dots:
        for y in range(150, N - 140, 64):
            for x in range(150, N - 140, 64):
                d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=(238, 242, 250, 38))
    return img


def option_a() -> Image.Image:
    """Four stepped bars, the island's Sui meter: black -> blue -> white."""
    img = tile()
    d = ImageDraw.Draw(img)
    heights = (230, 380, 300, 470)
    w, gap, base = 120, 44, 760
    x0 = (N - (4 * w + 3 * gap)) // 2
    for i, h in enumerate(heights):
        x = x0 + i * (w + gap)
        steps = 5
        for k in range(steps):                     # stepped gradient inside each bar
            y1 = base - h * k / steps
            y0 = base - h * (k + 1) / steps
            d.rectangle((x, y0 + 6, x + w, y1), fill=ramp(0.32 + 0.55 * (k + 1) / steps
                                                           + 0.04 * i) + (255,))
    return img


def option_b() -> Image.Image:
    """One electric-blue triangle, the Sui tag mark, and a single white dot."""
    img = tile(dots=False)
    d = ImageDraw.Draw(img)
    cx, top, bot, half = N // 2, 300, 700, 230
    d.polygon([(cx, top), (cx + half, bot), (cx - half, bot)], fill=BLUE + (255,))
    d.ellipse((cx + 250, 250, cx + 300, 300), fill=WHITE + (255,))
    return img


def option_c() -> Image.Image:
    """A blocky J made of square steps, navy at the top to white at the bottom."""
    img = tile()
    d = ImageDraw.Draw(img)
    b, g = 104, 12
    cells = [(2, 0), (3, 0), (4, 0), (4, 1), (4, 2), (4, 3), (4, 4), (4, 5), (3, 5),
             (2, 5), (1, 5), (1, 4)]
    x0, y0 = (N - 6 * b) // 2 + 20, (N - 6 * b) // 2
    for cx, cy in cells:
        v = 0.52 + 0.4 * cy / 5
        x, y = x0 + cx * b, y0 + cy * b
        d.rectangle((x + g // 2, y + g // 2, x + b - g // 2, y + b - g // 2),
                    fill=ramp(v) + (255,))
    return img


OPTIONS = {"a": ("Bars", option_a), "b": ("Triangle", option_b), "c": ("Blocky J", option_c)}


def sheet(imgs: dict[str, Image.Image]) -> Image.Image:
    """The options side by side: big, then at real desktop sizes (64, 48, 32) on a
    plain dark and a plain light background."""
    W, H = 1500, 640
    out = Image.new("RGB", (W, H), (32, 34, 40))
    d = ImageDraw.Draw(out)
    d.rectangle((0, 470, W, H), fill=(226, 230, 238))
    for i, (key, img) in enumerate(imgs.items()):
        x = 60 + i * 480
        out.paste(img.resize((300, 300), Image.LANCZOS), (x, 40), img.resize((300, 300), Image.LANCZOS))
        d.text((x, 360), f"{key.upper()}  {OPTIONS[key][0]}", fill=(230, 232, 240))
        sx = x
        for s in (64, 48, 32):
            small = img.resize((s, s), Image.LANCZOS)
            out.paste(small, (sx, 395), small)
            out.paste(small, (sx, 520), small)
            sx += s + 30
    return out


def apply(key: str) -> None:
    import subprocess
    img = OPTIONS[key][1]()
    ico = ROOT / "assets" / "jarvis.ico"
    ico.parent.mkdir(exist_ok=True)
    img.resize((256, 256), Image.LANCZOS).save(ico, sizes=[(s, s) for s in SIZES])
    DESKTOP_LNK = Path.home() / "Desktop" / "Jarvis.lnk"
    ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut("
          f"'{DESKTOP_LNK}'); "
          f"$s.IconLocation = '{ico},0'; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    print("icon:", ico)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", choices=sorted(OPTIONS))
    a = ap.parse_args()
    if a.apply:
        apply(a.apply)
        return
    out = ROOT / "previews"
    out.mkdir(exist_ok=True)
    imgs = {k: f() for k, (_, f) in OPTIONS.items()}
    for k, img in imgs.items():
        img.resize((256, 256), Image.LANCZOS).save(out / f"logo_{k}.png")
    sheet(imgs).save(out / "logo_options.png")
    print("saved", out / "logo_options.png")


if __name__ == "__main__":
    main()
