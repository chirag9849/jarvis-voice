"""Renders the island on made-up backgrounds (no real screen): previews/island_glass.png
(states on three backgrounds + a 3x close-up of the edge) and previews/island_wave.gif
(listening, then a result). The backgrounds have straight lines and text so the lensing
at the edge shows.

    .venv\\Scripts\\python scripts\\preview_island.py [--scale 1.25]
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

island.use_open_fonts()      # Linux / macOS: an open font in place of Segoe UI

ap = argparse.ArgumentParser()
ap.add_argument("--scale", type=float, default=1.25)
ap.add_argument("--theme", default="glass", choices=["glass", "sui"])
ap.add_argument("--long", action="store_true",
                help="only the long-text cases (2026-11-18): a 1920 x 1080 made-up screen, "
                     "previews/island_long_<theme>_<scale>.png")
cli = ap.parse_args()
OUT = ROOT / "previews"
OUT.mkdir(exist_ok=True)
s = cli.scale
small_f = island.font(round(11 * s), "regular")


def backdrop(w: int, h: int, kind: int) -> Image.Image:
    """A bright web page, a dark video frame, a colourful picture: all with straight
    lines and text, which bend at the glass's edge."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    if kind == 0:
        img = np.full((h, w, 3), 247, np.float32)
    elif kind == 1:
        img = np.stack([22 + 40 * (x / w), 26 + 26 * (y / h), 36 + 50 * (1 - x / w)], -1)
    else:
        img = np.stack([210 * (1 - x / w) + 40, 80 + 90 * (y / h), 110 + 130 * (x / w)], -1)
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(im)
    ink = (40, 44, 60) if kind == 0 else (235, 235, 245)
    for yy in range(8, h, round(15 * s)):
        d.text((12, yy), "The quick brown fox jumps over the lazy dog. " * 3, font=small_f,
               fill=ink)
    for i in range(6):
        d.rectangle((40 + i * 130, 10 + (i % 3) * 18, 100 + i * 130, 60 + (i % 2) * 24),
                    fill=((60 + i * 40) % 255, 110 + i * 10, 210 - i * 22))
    for xx in range(0, w, round(26 * s)):
        d.line((xx, 0, xx, h), fill=(255, 80, 80) if kind != 1 else (255, 140, 140), width=1)
    return im


def place(bg: Image.Image, isl: Island, st: State, t: float, shimmer: float = -1):
    lay = isl.layout(st)
    x0 = (bg.width - lay.w) // 2
    y0 = bg.height - lay.h - round(18 * s)
    m = isl.margin
    behind = bg.crop((x0 - m, y0 - m, x0 + lay.w + m, y0 + lay.h + m))
    fr = isl.frame(st, lay.w, lay.h, t, shimmer=shimmer, lay=lay, backdrop=behind)
    out = bg.convert("RGBA")
    out.alpha_composite(fr, (x0 - isl.pad, y0 - isl.pad))
    return out, (x0, y0, lay.w, lay.h)


LONG_CASES = [
    ("short", State("done", "Got it", "Play Seedhe Maut on Spotify",
                    action="♫  Spotify  ·  Seedhe Maut")),
    ("answer", State("message", "Jarvis", "You have spent about 41 rupees this month on "
                     "Claude and 12 on ElevenLabs, the most on any day was the 14th with 6 "
                     "rupees, and at this pace the month ends near 90, well under your 300 "
                     "limit. The biggest single cost was the long Hindi song search.")),
    ("question", State("message", "Jarvis asks", "Which one do you mean: the Netflix show "
                       "Dark, the Spotify album Dark Side of the Moon, the YouTube video "
                       "called Dark Web Explained, or the file named dark_notes.txt in your "
                       "Documents folder? Say the name or the number.")),
    ("action", State("done", "Got it", "Play the second video on Think School",
                     action="▶  YouTube  ·  Think School  ·  the second "
                            "video on the channel Videos page, then put it on screen two "
                            "full screen and turn the volume down a little for the night")),
    ("restricted", State("message", "Restricted", "I won't do that: it deletes things, and "
                         "deleting is always blocked. " * 4, error=True, restricted=True)),
    ("very long", State("message", "Jarvis", ("Here is everything I found, in order. " * 28),
                        full=True)),
    ("huge", State("message", "Jarvis", "lorem ipsum dolor sit amet " * 160)),
]


def first_card() -> str:
    """Control mode's first card as a friend sees it, with the settings of config.example.toml."""
    import tomllib

    from jarvis import control_start
    return control_start.card(tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8")), False, False)


def long_cases() -> None:
    """Long text on a made-up 1920 x 1080 screen (1040 usable), at this scale and theme."""
    W, H = 1920, 1040
    sc = Island(s, max_w=W - 2 * round(28 * 0.6 * s), theme=cli.theme, screen_w=W,
                screen_h=H)
    tiles = []
    cases = [*LONG_CASES, ("control mode's first card", State("message", "Jarvis", first_card(), full=True))]
    for i, (name, st) in enumerate(cases):
        lay = sc.layout(st)
        bg = backdrop(W, min(H, max(160, lay.h + round(60 * s))), i % 3)
        im, _ = place(bg, sc, st, t=1.5, shimmer=-1)
        print(f"{cli.theme} x{s}: {name}: {lay.w} x {lay.h}, {len(lay.lines)} lines, "
              f"pages {lay.pages}, {lay.w / W:.0%} of the width")
        tiles.append(im.convert("RGB"))
    sheet = Image.new("RGB", (W, sum(t.height for t in tiles) + 6 * len(tiles)), (16, 16, 20))
    y = 0
    for t in tiles:
        sheet.paste(t, (0, y))
        y += t.height + 6
    out = OUT / f"island_long_{cli.theme}_{s:g}.png"
    sheet.save(out)
    print(out, sheet.size)


if cli.long:
    long_cases()
    sys.exit(0)

isl = Island(s, theme=cli.theme)
states = [
    State("listening", "Listening", "play seedhe maut on spot", dim_text=True, level=0.7),
    State("done", "Got it", "Play Seedhe Maut on Spotify", action="♫  Spotify  ·  Seedhe Maut"),
    State("message", "Jarvis asks", "Which show? Netflix is open on its home page."),
]
tiles = []
for i, st in enumerate(states):
    bg = backdrop(round(560 * s), round(110 * s), i)
    im, box = place(bg, isl, st, t=1.5 + i, shimmer=0.55 if st.mode == "done" else -1)
    tiles.append(im)
    if i == 0:
        x0, y0, w, h = box
        crop = im.crop((x0 - 12, y0 - 12, x0 + round(110 * s), y0 + h + 12))
        zoom = crop.resize((crop.width * 3, crop.height * 3), Image.LANCZOS)
W = max(max(t.width for t in tiles), zoom.width)
sheet = Image.new("RGB", (W, sum(t.height for t in tiles) + zoom.height + 10), (16, 16, 20))
y = 0
for t in tiles:
    sheet.paste(t.convert("RGB"), (0, y))
    y += t.height
sheet.paste(zoom.convert("RGB"), (0, y + 10))
sheet.save(OUT / f"island_{cli.theme}.png")
print(OUT / f"island_{cli.theme}.png", sheet.size)

bg = backdrop(round(520 * s), round(96 * s), 2)
frames = []
for k in range(56):
    t = k / 14
    if k < 34:
        st = State("listening", "Listening", "play seedhe maut on spot" if k > 12 else "",
                   dim_text=True, level=0.5 + 0.5 * abs(np.sin(k * 0.7)))
        frames.append(place(bg, isl, st, t)[0].convert("RGB"))
    else:
        st = State("done", "Got it", "Play Seedhe Maut on Spotify",
                   action="♫  Spotify  ·  Seedhe Maut")
        frames.append(place(bg, isl, st, t, shimmer=(k - 34) / 14)[0].convert("RGB"))
frames[0].save(OUT / f"island_{cli.theme}.gif", save_all=True, append_images=frames[1:],
               duration=70, loop=0)
print(OUT / f"island_{cli.theme}.gif")
