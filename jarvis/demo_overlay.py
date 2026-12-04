"""Plays a fake voice command through the overlay so it can be checked by eye.

    python -m jarvis.demo_overlay              # full fake session, then exits
    python -m jarvis.demo_overlay --freeze final --rect-file box.json
        # stops on one state for a few seconds and writes the box position,
        # so a screenshot of just that area can be taken
"""
from __future__ import annotations

import argparse
import json
import math
import threading
import time

from .config import load_config
from .overlay import Overlay

WORDS = "play lofi hip hop on youtube".split()


def _talk(ov: Overlay, seconds: float) -> None:
    t0 = time.time()
    while time.time() - t0 < seconds:
        t = time.time() - t0
        ov.level(0.35 + 0.35 * abs(math.sin(t * 7)) + 0.2 * abs(math.sin(t * 13)))
        time.sleep(0.03)
    ov.level(0.0)


def session(ov: Overlay, freeze: str | None, freeze_s: float, rect_file: str | None) -> None:
    def hold(state: str) -> None:
        if freeze == state:
            time.sleep(0.4)
            if rect_file:
                import ctypes
                key, alpha, flags = ctypes.c_ulong(), ctypes.c_ubyte(), ctypes.c_ulong()
                ctypes.windll.user32.GetLayeredWindowAttributes(
                    ov._hwnd(), ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags))
                print(f"layered alpha={alpha.value} flags={flags.value}", flush=True)
                with open(rect_file, "w") as f:
                    json.dump(ov.rect, f)
            time.sleep(freeze_s)

    time.sleep(0.5)
    ov.listening()
    hold("listening")
    for i in range(1, len(WORDS) + 1):
        ov.partial(" ".join(WORDS[:i]))
        _talk(ov, 0.28)
        if i == 3:
            hold("partial")
    ov.final("play lofi hip hop on youtube", "▶  YouTube  ·  lofi hip hop")
    hold("final")
    time.sleep(0.9)
    ov.hide().wait(2)
    time.sleep(0.6)
    ov.message("It's 7:42 pm.", status="Jarvis")
    hold("message")
    time.sleep(1.5)
    ov.hide().wait(2)
    ov.close()


def _add_backdrop(ov: Overlay) -> None:
    """A plain striped panel behind the box, so test screenshots show the
    box against a known background instead of whatever is on screen."""
    import tkinter as tk

    left, top, right, bottom = ov.work          # the screen the box picked
    w, h = ov.width + 160, int(360 * ov.s)
    x, y = left + (right - left - w) // 2, bottom - h
    bd = tk.Toplevel(ov.root)
    bd.overrideredirect(True)
    bd.attributes("-topmost", True)
    bd.geometry(f"{w}x{h}+{x}+{y}")
    c = tk.Canvas(bd, width=w, height=h, bg="#EDEDED", highlightthickness=0)
    c.pack()
    for i in range(0, h, int(22 * ov.s)):
        c.create_text(10, i + 4, anchor="nw", fill="#111111",
                      text="backdrop text " * 20, font=("Segoe UI", 11))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--freeze", choices=["listening", "partial", "final", "message"])
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--rect-file")
    ap.add_argument("--backdrop", action="store_true")
    args = ap.parse_args()
    ov = Overlay(load_config()["overlay"])
    if args.backdrop:
        _add_backdrop(ov)
    threading.Thread(target=session, args=(ov, args.freeze, args.seconds, args.rect_file),
                     daemon=True).start()
    ov.run()


if __name__ == "__main__":
    main()
