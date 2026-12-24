"""Does control mode read and close tabs in another browser than Brave on this PC (Chrome, Edge, ...)?

    .venv\\Scripts\\python scripts\\control_tabs_check.py --browser "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"

It uses only a window it made itself: three made-up pages in a temporary folder, opened in a new browser process with a
temporary profile of its own. The window is taken by three checks together: it was not there before, it belongs to the
process started here, and its title holds a number made up for this run. No other window is read, brought up or closed;
no key and no mouse is used; nothing goes to Claude or the web. One tab of its own is closed by the tab's own small x,
the way control mode does it. At the end the process started here is stopped and the folder deleted.

Every line says "ours". Exit code: 0 all right, 1 something is wrong, 2 it can't run here.
"""
from __future__ import annotations

import argparse
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
PAGES = ("Tea", "Rain", "Lamp")


def judge(mark: str, before: list[dict], pressed: bool, after: list[dict]) -> list[tuple[str, bool]]:
    """What was read before and after Rain's x was pressed ({"title", "showing"} of each tab): the checks."""
    want = [f"{p} {mark}" for p in PAGES]
    left = [t for t in want if not t.startswith("Rain")]
    return [("all three tabs are read, in their order", [t["title"] for t in before] == want),
            ("exactly one is the tab that shows", sum(bool(t["showing"]) for t in before) == 1),
            ("a tab has its own x that can be pressed", pressed),
            ("only that tab is closed", [t["title"] for t in after] == left)]


def close_own(tab: dict) -> bool:
    for c in tab["tab"].GetChildren():
        if c.ControlTypeName == "ButtonControl" and re.match(r"close\b", c.Name or "", re.I):
            c.GetInvokePattern().Invoke()
            return True
    return False


def until(read, count: int, seconds: float = 10.0) -> list[dict]:
    end = time.monotonic() + seconds
    while True:
        got = read()
        if len(got) == count or time.monotonic() > end:
            return got
        time.sleep(0.3)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--browser", required=True, help="the browser's program (.exe)")
    path = ap.parse_args().browser
    if sys.platform != "win32" or not Path(path).is_file():
        print("This needs Windows." if sys.platform != "win32" else f"No browser at {path}.")
        return 2
    import uiautomation as auto

    from jarvis import browser, whichbrowser
    from jarvis.winfocus import top_windows
    whichbrowser.use(whichbrowser.Browser(path, whichbrowser.kind_of(path), "trial"))
    mark, folder = secrets.token_hex(4), Path(tempfile.mkdtemp(prefix="jarvis-tabs-"))
    pages = []
    for p in PAGES:
        f = folder / f"{p}.html"
        f.write_text(f"<!doctype html><title>{p} {mark}</title><p>{p}, a made-up page.</p>", encoding="utf-8")
        pages.append(f.as_uri())
    old = {h for h, _, _ in top_windows()}
    proc = subprocess.Popen([path, f"--user-data-dir={folder / 'profile'}", "--no-first-run", "--no-default-browser-check",
                             "--disable-extensions", "--window-size=1000,700", "--window-position=40,40", "--new-window", *pages])
    print(f"ours: started {whichbrowser.name()}, process {proc.pid}")

    def ours() -> int:
        return next((h for h, p, t in top_windows() if h not in old and p == proc.pid and mark in t), 0)

    def read() -> list[dict]:
        hwnd = ours()
        return browser.brave_tabs(wins=[auto.ControlFromHandle(hwnd)]) if hwnd else []
    try:
        end = time.monotonic() + 20
        while not ours() and time.monotonic() < end:
            time.sleep(0.2)
        if not ours():
            print("Our window didn't come (or is not provably ours), so nothing was read.")
            return 1
        before = until(read, len(PAGES))
        rain = next((t for t in before if t["title"] == f"Rain {mark}"), None)
        pressed = rain is not None and close_own(rain)
        checks = judge(mark, before, pressed, until(read, len(PAGES) - 1) if pressed else before)
        for what, ok in checks:
            print(f"ours: {'ok   ' if ok else 'WRONG'} {what}")
        return 0 if all(ok for _, ok in checks) else 1
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
        print(f"ours: stopped process {proc.pid}")
        time.sleep(1)
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
