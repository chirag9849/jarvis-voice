"""The guided mic test: it shows one line at a time, he says it to the running Jarvis on his
own mic, and it writes down how fast and how right that went. About 12 minutes.

    .venv\\Scripts\\python scripts\\mic_test.py              # what it will ask, nothing starts
    .venv\\Scripts\\python scripts\\mic_test.py --start      # the test (Enter starts each part)
    .venv\\Scripts\\python scripts\\mic_test.py --start --only correction,"his click"

Jarvis must be running as usual. While the test runs, Jarvis refuses everything that is not
on the test's safe list (jarvis/guided.py): volume up to 60, play / pause, a Notepad window
and its menus. The script opens one empty Notepad itself and moves only that window. Enter
skips a line, Ctrl+C ends the test; the results so far are kept.

It costs what those commands cost anyway. Results: data/mic_test.jsonl (numbers, tool names
and right / wrong; no words), shown with scripts/speed_report.py.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from jarvis import guided  # noqa: E402

WAIT_S = 25.0             # a line with nothing carried out by then counts as missed
SETTLE_S = 4.0            # after a command: a second one may follow (stop, correction)


def new_lines(path: Path, at: int) -> tuple[list[dict], int]:
    """The records written after byte `at`, and the new end."""
    if not path.exists():
        return [], 0
    size = path.stat().st_size
    if size < at:
        at = 0                                   # a new file began
    with path.open("rb") as f:
        f.seek(at)
        data = f.read()
    end = data.rfind(b"\n") + 1
    out = []
    for line in data[:end].splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out, at + end


def args_of(commands: Path, cid: str | None) -> tuple[str | None, dict]:
    """(tool, args) of that command from the command log, on this PC only."""
    if cid and commands.exists():
        for line in reversed(commands.read_text("utf-8").splitlines()[-40:]):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("audio") == cid:
                return r.get("tool"), dict(r.get("args") or {})
    return None, {}


class Test:
    def __init__(self, data: Path, say=print, clock=time.monotonic, sleep=time.sleep,
                 skipped=lambda: False, shake=lambda on: None):
        self.data, self.say, self.clock, self.sleep = data, say, clock, sleep
        self.skipped, self.shake = skipped, shake
        self.timing, self.commands = data / "timing.jsonl", data / "command_log.jsonl"
        self.at = self.timing.stat().st_size if self.timing.exists() else 0
        self.rows: list[dict] = []

    def keep(self, row: dict) -> None:
        self.rows.append(row)
        with (self.data / "mic_test.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")

    def wait(self, seconds: float, settle: float | None = SETTLE_S) -> list[dict]:
        """The commands Jarvis carried out within `seconds`; once there was one, until
        `settle` seconds bring no other (None: always the whole time)."""
        got, end = [], self.clock() + seconds
        while self.clock() < end and not self.skipped():
            new, self.at = new_lines(self.timing, self.at)
            if new:
                got += new
                if settle is not None:
                    end = min(end, self.clock() + settle)
            self.sleep(0.2)
        return got

    def one(self, item: dict, k: int, n: int) -> dict:
        guided.write_label(item["id"], self.data)
        self.say(f"\n{k} of {n}   [{item['kind']}]\n   Hey Jarvis,  {item['say']}")
        if item["kind"] == "stale screen":
            self.shake(True)
        try:
            quiet = item["kind"] in ("half, then silence", "stop, then else") or \
                "Hey Jarvis" in item["say"]
            got = self.wait(WAIT_S, 9.0 if quiet else SETTLE_S)
        finally:
            self.shake(False)
        last = got[-1] if got else {"ms": {}, "end": "none", "path": "before"}
        tool, args = args_of(self.commands, last.get("id"))
        row = dict(last, source="guided", item=item["id"], kind=item["kind"],
                   commands=len(got),
                   judge=guided.judge(item, tool or last.get("tool"), args,
                                       str(last.get("end"))))
        if any(r.get("end") == "failed" and r.get("result") == "no" for r in got):
            row["failed"] = True
        self.keep(row)
        self.say(f"   {row['judge']}")
        return row

    def background(self, seconds: float = guided.BACKGROUND_S) -> dict:
        """A talking video, nothing said: everything Jarvis does is a mistake."""
        got, end = [], self.clock() + seconds
        while self.clock() < end and not self.skipped():
            guided.write_label("background", self.data)
            got += self.wait(min(30.0, max(0.1, end - self.clock())), None)
        acted = [r for r in got if "dispatch" in r["ms"]]
        for r in acted:
            self.keep(dict(r, source="guided", item="background", kind="background",
                           judge="false act"))
        if not acted:
            self.keep({"ms": {}, "end": "none", "path": "before", "source": "guided",
                       "item": "background", "kind": "background", "judge": "right"})
        self.say(f"   {len(acted)} actions, {len(got)} commands heard in it.")
        return {"heard": len(got), "acted": len(acted)}


class Notepad:
    """The one window the script itself opens, moves and closes."""

    def __init__(self):
        import ctypes
        import subprocess
        self.u = ctypes.windll.user32
        before = self._all()
        subprocess.Popen(["notepad.exe"])
        self.hwnd = 0
        for _ in range(50):
            time.sleep(0.1)
            new = self._all() - before
            if new:
                self.hwnd = new.pop()
                break
        self._on = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def _all(self) -> set[int]:
        import ctypes
        out: set[int] = set()

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def each(hwnd, _):
            name = ctypes.create_unicode_buffer(64)
            self.u.GetClassNameW(ctypes.c_void_p(hwnd), name, 64)
            if name.value == "Notepad" and self.u.IsWindowVisible(ctypes.c_void_p(hwnd)):
                out.add(int(hwnd))
            return True
        self.u.EnumWindows(each, None)
        return out

    def shake(self, on: bool) -> None:
        self._on.set() if on else self._on.clear()

    def _loop(self) -> None:
        """The stale screen: the window jumps 220 pixels and back, every 1.3 s."""
        import ctypes
        from ctypes import wintypes
        step = 220
        while True:
            self._on.wait()
            time.sleep(1.3)
            if self._on.is_set() and self.hwnd:
                r = wintypes.RECT()
                self.u.GetWindowRect(ctypes.c_void_p(self.hwnd), ctypes.byref(r))
                # NOSIZE | NOZORDER | NOACTIVATE
                self.u.SetWindowPos(ctypes.c_void_p(self.hwnd), None, r.left + step, r.top,
                                    0, 0, 0x0001 | 0x0004 | 0x0010)
                step = -step


def enter_pressed() -> bool:
    import msvcrt
    hit = False
    while msvcrt.kbhit():
        hit = msvcrt.getwch() in "\r\n" or hit
    return hit


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--only", default="", help="kinds, comma separated")
    ap.add_argument("--no-video", action="store_true", help="leave the video parts out")
    cli = ap.parse_args(argv)
    kinds = [k.strip() for k in cli.only.split(",") if k.strip()]
    items = [i for i in guided.ITEMS if not kinds or i["kind"] in kinds]
    over = [] if cli.no_video else [i for i in items if i["kind"] == "over a video"]
    plain = [i for i in items if i["kind"] != "over a video"]
    video = not cli.no_video and (not kinds or "over a video" in kinds)
    print(__doc__.split("\n\n")[0] + "\n")
    if not cli.start:
        for i in items:
            print(f"  {i['id']}  {i['kind']:20}{i['say']}")
        print("\nNothing started. Add --start when you have 12 quiet minutes.")
        return 0
    if sys.platform != "win32":
        print("This runs on the Windows PC only.")
        return 2
    from jarvis import app as app_mod
    from jarvis.config import DATA_DIR
    if not app_mod._is_running(app_mod.JARVIS_MUTEX):
        print("Jarvis isn't running. Start it first.")
        return 1
    if not (DATA_DIR / "timing.jsonl").exists():
        print("Jarvis has no timing records yet: say one command first, then start this.")
        return 1
    pad = Notepad()
    test = Test(DATA_DIR, skipped=enter_pressed, shake=pad.shake)
    n = len(plain) + len(over)
    try:
        input("Have a video open and paused in the browser. Say each line after \"Hey "
              "Jarvis\", wait for the next one. Enter to begin. ")
        for k, item in enumerate(plain, 1):
            test.one(item, k, n)
        if video:
            input("\nNow play a video where people talk, at your usual volume, and say "
                  "nothing for 5 minutes. Enter when it plays. ")
            test.background()
            input("\nLeave it playing and say the next lines over it. Enter to go on. ")
            for k, item in enumerate(over, len(plain) + 1):
                test.one(item, k, n)
    except KeyboardInterrupt:
        print("\nEnded early.")
    finally:
        guided.clear_label(DATA_DIR)
        pad.shake(False)
    import speed_report
    print("\n" + speed_report.report(test.rows))
    print("The Notepad window is yours to close. Records: data\\mic_test.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
