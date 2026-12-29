"""Renders the README pictures of the Jarvis box on made-up backgrounds (no real screen):
docs/demo.gif (one command: listening, working, done) and docs/screenshot.png (five
states, one per row, all the same width). Works on Windows, Linux and macOS; off Windows
it draws with an open font in place of Segoe UI, so the look is close, not exact.

    .venv\\Scripts\\python scripts\\readme_images.py [--scale 1.25] [--out docs]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jarvis import island  # noqa: E402
from jarvis.island import Island, State  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--scale", type=float, default=1.25)
ap.add_argument("--out", default=str(ROOT / "docs"))
cli = ap.parse_args()
open_fonts = island.use_open_fonts()
s = cli.scale
OUT = Path(cli.out)
OUT.mkdir(parents=True, exist_ok=True)
W, H = round(560 * s), round(104 * s)          # one row: room for the widest box
FPS = 14

# Made-up backgrounds: a soft wallpaper with a blurred "window" or two, like a desktop
# seen behind the box. No real screen, app or person.
PALETTES = [((32, 36, 72), (120, 52, 92)), ((236, 238, 244), (206, 214, 232)),
            ((238, 96, 112), (60, 120, 236)), ((22, 26, 38), (52, 66, 98)),
            ((250, 250, 252), (226, 230, 240))]


def backdrop(kind: int) -> Image.Image:
    a, b = (np.array(c, np.float32) for c in PALETTES[kind % len(PALETTES)])
    x = np.linspace(0, 1, W, dtype=np.float32)[None, :, None]
    y = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
    img = a * (1 - 0.7 * x - 0.3 * y) + b * (0.7 * x + 0.3 * y)
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(im)
    light = sum(PALETTES[kind % len(PALETTES)][0]) > 400
    win = (255, 255, 255) if not light else (60, 110, 210)
    d.rectangle((round(40 * s), round(14 * s), round(170 * s), H + 10), fill=win)
    d.rectangle((round(210 * s), round(46 * s), round(300 * s), H + 10),
                fill=(70, 130, 220) if not light else (120, 120, 140))
    d.rectangle((round(330 * s), round(28 * s), round(500 * s), round(40 * s)),
                fill=(150, 160, 190))
    return im.filter(ImageFilter.GaussianBlur(round(5 * s)))


def place(bg: Image.Image, isl: Island, st: State, t: float, w: int | None = None,
          shimmer: float = -1) -> Image.Image:
    lay = isl.layout(st)
    w = w or lay.w
    x0 = (bg.width - w) // 2
    y0 = bg.height - lay.h - round(14 * s)
    m = isl.margin
    behind = bg.crop((x0 - m, y0 - m, x0 + w + m, y0 + lay.h + m))
    fr = isl.frame(st, w, lay.h, t, shimmer=shimmer, lay=lay, backdrop=behind)
    out = bg.convert("RGBA")
    out.alpha_composite(fr, (x0 - isl.pad, y0 - isl.pad))
    return out.convert("RGB")


isl = Island(s, max_w=W - round(40 * s))
HEARD = "play kesariya on spotify"
DONE = State("done", "Got it", "Play Kesariya on Spotify", action="♫  Spotify  ·  Kesariya")

# --- the GIF: listening (the words come in), working, done, a short hold -----------------
bg = backdrop(0)
frames: list[Image.Image] = []
words = HEARD.split()
t = 0.0
width, vel = float(isl.min_w), 0.0
plan = ([("listen", k) for k in range(30)] + [("work", k) for k in range(14)]
        + [("done", k) for k in range(30)])
for phase, k in plan:
    t += 1 / FPS
    if phase == "listen":
        said = " ".join(words[:max(0, (k - 4) // 4)])
        st = State("listening", "Listening", said, dim_text=True,
                   level=0.45 + 0.45 * abs(np.sin(k * 0.8)))
    elif phase == "work":
        st = State("thinking", "Working on it", "Play Kesariya on Spotify")
    else:
        st = DONE
    target = isl.layout(st).w
    for _ in range(4):                       # the island's own spring, 4 steps a frame
        width, vel = island.spring(width, vel, target, 1 / (FPS * 4))
    shimmer = k / 14 if phase == "done" and k < 14 else -1
    frames.append(place(bg, isl, st, t, w=max(isl.min_w, round(width)), shimmer=shimmer))
gif = OUT / "demo.gif"
# One palette, no dithering: a smaller file. Its random-looking bytes can still read as a
# blocked word to the publish scan; if that flags demo.gif, change the colour count.
palette = frames[-1].quantize(128)
frames = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
frames[0].save(gif, save_all=True, append_images=frames[1:], duration=round(1000 / FPS),
               loop=0, optimize=True)
print(gif, frames[0].size, len(frames), "frames")

# --- the still: five states, one row each, all the same width -----------------------------
rows = [
    State("listening", "Listening", "play kesariya on spot", dim_text=True, level=0.7),
    State("thinking", "Working on it", "Play Kesariya on Spotify"),
    DONE,
    State("message", "Jarvis asks", "Which show? Netflix is open on its home page."),
    State("message", "Restricted", "I won't do that: deleting is always blocked.",
          error=True, restricted=True),
]
gap = round(4 * s)
sheet = Image.new("RGB", (W, len(rows) * (H + gap) - gap), (16, 16, 20))
for i, st in enumerate(rows):
    sheet.paste(place(backdrop(i), isl, st, t=1.5 + i, shimmer=0.55 if st.mode == "done" else -1),
                (0, i * (H + gap)))
png = OUT / "screenshot.png"
sheet.save(png, optimize=True)
print(png, sheet.size, "(open fonts)" if open_fonts else "(Segoe UI)")
