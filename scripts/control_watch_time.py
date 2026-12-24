"""Do Windows' events for control mode's live map (jarvis/control_watch.py) arrive on this PC, and what does the map cost?

    .venv\\Scripts\\python scripts\\control_watch_time.py [--check] [--browser PATH] [--out FILE] [--away 30]

--check: only the proof that events arrive (about 20 s). Without it the same proof comes first, and only if it holds
the times and the CPU and memory are measured (about 2 and a half minutes; it ends itself after LIMIT_S).

What it touches: only a window it made itself, a page in a temporary folder in a new browser process with its own
temporary profile. The window is taken by three checks together (it was not there before, it belongs to the process
started here, its title holds a number made up for this run) and is checked again before every read. It opens without
taking the front, and nothing here ever brings a window to the front, clicks or types. Of the screen no picture is
taken. Windows' events of other windows are thrown away unread; no other window's title or content is kept or written.

It stops at once when somebody touches the mouse or keyboard, a game runs or the PC is locked, and doesn't begin when
the PC was used in the last --away seconds. The browser is in a Windows job that ends with this script, also when the
script crashes or is stopped; the folder of a run that crashed is deleted by the next one.

All it says is in one UTF-8 file (--out, else data/control_watch_time.txt) and on the screen; every line says "ours".
Exit code: 0 good; 1 something is not right; 2 it can't run here; 3 stopped because the PC is used, a game runs or it
is locked; 4 it took too long.
"""
from __future__ import annotations

import argparse
import ctypes
import logging
import os
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

LIMIT_S = 170.0            # the whole run
LEAVE_S = 8.0              # after a stop the run may take so long to tidy up, then it is ended from outside
SETTLE_S = 4.0             # a new browser is busy with itself for so long
BASE_S, MAP_S = 12.0, 60.0
CHANGE_S = 5.0             # the page changes so often while CPU is measured
EVENT_S = 4.0              # an event that takes longer has not arrived
PREFIX, SIGN = "jarvis-watch-", "ours.txt"
GOOD, WRONG, CANT, STOPPED, LATE = range(5)

# The page looks into state.js twice a second and shows the number in it, so a change comes when the script says so.
CHANGING = """<p id="clock">change 0</p><script>let shown = 0;
function state(n, title) { if (n !== shown) { shown = n; document.getElementById("clock").textContent = "change " + n; }
if (title) document.title = title; }
setInterval(() => { const s = document.createElement("script"); s.src = "state.js?" + Date.now();
s.onload = s.onerror = () => s.remove(); document.head.append(s); }, 500);</script></main>"""


class Stop(Exception):
    """The run has to end now; the reason was said already."""


class Log:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.f, self.lock = path, open(path, "w", encoding="utf-8"), threading.Lock()

    def __call__(self, text: str) -> None:
        with self.lock:
            for line in str(text).splitlines():
                line = f"[{time.strftime('%H:%M:%S')}] ours: {line}"
                self.f.write(line + "\n")
                try:
                    print(line, flush=True)
                except (OSError, UnicodeError, ValueError):      # no screen, or one with few letters: the file has it
                    pass
            self.f.flush()


class Said(logging.Handler):
    """What the map itself logs (counts and names of errors)."""

    def __init__(self, say):
        super().__init__(logging.INFO)
        self.say = say

    def emit(self, record):
        self.say(f"log: {record.getMessage()}")


class Job:
    """A Windows job for the browser started here: it counts the CPU of all its processes, also of those that have
    ended, and Windows ends them all when this script ends, however it ends."""

    def __init__(self):
        from ctypes import wintypes
        c64, u32, size = ctypes.c_int64, ctypes.c_uint32, ctypes.c_size_t

        class Basic(ctypes.Structure):
            _fields_ = [("a", c64), ("b", c64), ("flags", u32), ("c", size), ("d", size),
                        ("e", u32), ("f", size), ("g", u32), ("h", u32)]

        class Limits(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("more", size * 4)]

        class Count(ctypes.Structure):
            _fields_ = [("user", c64), ("kernel", c64), ("rest", c64 * 2), ("n", u32 * 4)]
        self.Count = Count
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        H, P = wintypes.HANDLE, ctypes.c_void_p
        k.CreateJobObjectW.argtypes, k.CreateJobObjectW.restype = [P, wintypes.LPCWSTR], H
        k.SetInformationJobObject.argtypes = [H, ctypes.c_int, P, wintypes.DWORD]
        k.QueryInformationJobObject.argtypes = [H, ctypes.c_int, P, wintypes.DWORD, P]
        k.AssignProcessToJobObject.argtypes = [H, H]
        k.TerminateJobObject.argtypes = [H, wintypes.UINT]
        self.h = k.CreateJobObjectW(None, None)
        limits = Limits()
        limits.basic.flags = 0x2000                      # KILL_ON_JOB_CLOSE
        if not self.h or not k.SetInformationJobObject(self.h, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise OSError("no job")

    def take(self, proc) -> None:
        if not self.k.AssignProcessToJobObject(self.h, int(proc._handle)):
            raise OSError("the browser didn't go into the job")

    def cpu_s(self) -> float:
        c = self.Count()
        if not self.k.QueryInformationJobObject(self.h, 1, ctypes.byref(c), ctypes.sizeof(c), None):
            raise OSError("no count")
        return (c.user + c.kernel) / 1e7

    def end(self) -> None:
        self.k.TerminateJobObject(self.h, 0)


class Run:
    def __init__(self, a, say):
        from jarvis.control_watch import WinEvents
        self.a, self.say, self.pc = a, say, WinEvents()
        self.why, self.code = "", GOOD
        self.over, self.done = threading.Event(), threading.Event()
        self.began, self.folder, self.job, self.proc = time.monotonic(), None, None, None
        self.hwnd, self.pid, self.mark, self.n = 0, 0, "", 0

    # ---- stopping ----

    def stop(self, why: str, code: int) -> None:
        if self.over.is_set():
            return
        self.why, self.code = why, code
        self.over.set()
        self.say(f"STOP: {why}")
        self.close()                                     # the window goes at once, whatever the rest is doing

    def may(self) -> None:
        if self.over.is_set():
            raise Stop

    def nap(self, s: float) -> None:
        self.over.wait(s)
        self.may()

    def used(self) -> bool:
        """Did somebody touch the mouse or keyboard since this began? Nothing here ever makes such input."""
        return self.pc.idle_s() < time.monotonic() - self.began - 0.2

    def guard(self) -> None:
        look = 0.0
        while not self.done.wait(0.1):
            try:
                now = time.monotonic()
                if self.over.is_set():
                    if now - self.at > LEAVE_S:
                        self.say(f"it didn't end by itself: ended from outside. END, exit code {self.code}")
                        self.sweep()
                        os._exit(self.code)
                    continue
                self.at = now
                if now - self.began > LIMIT_S:
                    self.stop(f"it took more than {LIMIT_S:.0f} s", LATE)
                elif self.used():
                    self.stop("somebody uses the PC", STOPPED)
                elif now - look >= 1.0:
                    look = now
                    why = self.pc.off()
                    if why:
                        self.stop({"game": "a game runs", "locked": "the PC is locked"}.get(why, why), STOPPED)
                    elif self.hwnd and not self.ours() and self.hwnd:
                        self.stop("our window is gone", WRONG)
            except Exception as e:                       # what can't be told counts as no
                self.stop(f"it can't be told whether somebody uses the PC ({type(e).__name__})", STOPPED)

    # ---- our window ----

    def open(self, name: str) -> None:
        """A new browser of our own, with our page. Without the front: SHOWNOACTIVATE."""
        import control_see_time as cst

        from jarvis.winfocus import top_windows
        self.may()
        before = {h for h, _, _ in top_windows()}
        self.mark, self.n = secrets.token_hex(4), 0
        self.folder = Path(tempfile.mkdtemp(prefix=PREFIX))
        (self.folder / SIGN).write_text("made by scripts/control_watch_time.py; it may be deleted\n", encoding="utf-8")
        (self.folder / "page.html").write_text(cst.page(self.mark, self.a.size).replace("</main>", CHANGING), encoding="utf-8")
        self.change(0)
        start = subprocess.STARTUPINFO()
        start.dwFlags, start.wShowWindow = 1, 4          # USESHOWWINDOW, SW_SHOWNOACTIVATE
        job = Job()
        self.proc = subprocess.Popen([
            self.a.browser, f"--user-data-dir={self.folder / 'profile'}", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-component-update",
            "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
            "--disable-features=CalculateNativeWinOcclusion", "--window-size=1200,900", "--window-position=40,40",
            "--new-window", (self.folder / "page.html").as_uri()], startupinfo=start)
        self.pid = self.proc.pid
        try:
            job.take(self.proc)
        except OSError:
            self.proc.kill()
            raise
        self.job = job
        self.say(f"{name}: started our own browser, process {self.pid}")
        end = time.monotonic() + 20
        while time.monotonic() < end:
            self.nap(0.2)
            hwnd = next((h for h, p, t in top_windows() if h not in before and p == self.pid and self.mark in t), 0)
            if hwnd:
                self.hwnd = hwnd
                self.say(f"{name}: window {hwnd} (new, of our process, with our number in its title)")
                self.nap(SETTLE_S)
                return
        self.say("our window didn't come, or is not provably ours: nothing was read")
        raise Stop

    def ours(self) -> bool:
        from ctypes import wintypes

        from jarvis.winfocus import top_windows
        p = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(self.hwnd, ctypes.byref(p))
        return bool(self.hwnd) and p.value == self.pid and any(
            h == self.hwnd and self.mark in t for h, _, t in top_windows())

    def change(self, n: int, title: str = "") -> None:
        text, new = f'state({n}, "{title}");', self.folder / "new.js"
        new.write_text(text, encoding="utf-8")
        for _ in range(50):
            try:
                os.replace(new, self.folder / "state.js")
                break
            except PermissionError:                      # the page reads it at this moment
                time.sleep(0.02)
        self.n = n

    def close(self) -> None:
        job, self.job, self.hwnd = self.job, None, 0
        if job is not None:
            job.end()                                    # exactly the processes of our job, never by a name
            self.say(f"stopped our browser, process {self.pid}")

    def sweep(self) -> None:
        folder, self.folder = self.folder, None
        for _ in range(20):
            if folder is None or not folder.exists():
                return
            shutil.rmtree(folder, ignore_errors=True)
            time.sleep(0.2)
        self.say("our temporary folder couldn't be deleted yet: the next run does it")

    # ---- the run ----

    def go(self) -> None:
        why = self.pc.off()
        idle = self.pc.idle_s()
        if why or idle < self.a.away:
            self.say("not started: " + {"game": "a game runs", "locked": "the PC is locked"}.get(
                why, why or f"somebody used the PC {idle:.0f} s ago (it wants {self.a.away:.0f} s of quiet)"))
            self.code = STOPPED
            return
        old_folders(self.say)
        self.began = self.at = time.monotonic()
        threading.Thread(target=self.guard, daemon=True, name="trial-guard").start()
        try:
            self.open("check")
            if not check(self):
                self.code = WRONG
                return
            if self.a.check:
                return
            self.close()
            self.sweep()
            self.open("cost")
            if not cost(self):
                self.code = WRONG
        except Stop:
            self.code = self.code or WRONG
        except Exception:
            if not self.over.is_set():                   # after a stop the window is gone, and a read may fail
                self.code = WRONG
                self.say(traceback.format_exc())
        finally:
            self.at = time.monotonic()
            self.close()
            self.sweep()
            self.done.set()


def old_folders(say) -> None:
    """Of runs that crashed: only folders with our name and our sign in them, and not of one that may still run."""
    for f in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        try:
            if (f / SIGN).is_file() and time.time() - (f / SIGN).stat().st_mtime > 2 * LIMIT_S:
                shutil.rmtree(f, ignore_errors=True)
                say("deleted the folder of an earlier run that crashed")
        except OSError:
            pass


def parts(run: Run):
    """World, See and the events, each with nothing in sight but our window."""
    from jarvis import control_see as cs
    from jarvis import control_watch as wt
    from jarvis import control_world as cw
    hwnd = run.hwnd

    class OurWindow(cs.Screen):
        def window(self, h):
            run.may()
            f = super().window(hwnd) if h == hwnd and run.ours() else None
            if f is None or run.mark not in f.title:
                raise RuntimeError("our window is gone")
            return f

        def front(self):
            return self.window(hwnd)

        def idle_s(self):                                # nobody touches the page
            return 50.0

        def pixels(self, h):                             # never a picture: it could fall back to the screen
            return None

        def picture(self, h):
            return None

        def focused(self, h):                            # it may be in another window
            return None

        def at(self, h, x, y):
            return []

    class OurEvents(wt.WinEvents):
        def __init__(self):
            super().__init__()
            self.came = []                               # (when, by Windows itself or by the page, what)

        def open(self, mark_):
            def ours(kind, h=0):
                if h != hwnd and kind != "off":
                    return
                name = threading.current_thread().name
                if len(self.came) < 100_000:
                    self.came.append((time.monotonic(), "window" if name == "control-watch-events" else "page", kind))
                mark_(kind, h)
            return super().open(ours)

        @staticmethod
        def _in_front(root):                             # ours stands for the front one, and never takes the front
            return root == hwnd

        def idle_s(self):
            return 50.0

        def title(self, h):
            return None

    class OurPc:
        """World's view of the PC: this one window."""
        clock = staticmethod(time.monotonic)

        def __init__(self):
            self.source = OurEvents()

        def read(self):
            f = screen.window(hwnd)
            return cw.Raw([cw.Win(hwnd, run.pid, f.exe, "Trial", f.title, 1, False, True, "")], [], True)

        def slow(self):
            return cw.Slow()

        def timers(self):
            return []

        def front_key(self):
            return hwnd, run.mark

        def events(self):
            return self.source

    screen = OurWindow()
    pc = OurPc()
    world = cw.World(pc=pc)
    return pc, world, cs.See(None, world, screen)


def look(run: Run, see, name: str = "look"):
    run.may()
    t = time.perf_counter()
    d = see.run(name, {}, "a trial of the script", None)
    return 1000 * (time.perf_counter() - t), d


def check(run: Run) -> bool:
    """Change our page and wait for the event. One line says whether it came."""
    pc, _, see = parts(run)
    src, say = pc.source, run.say
    t = time.monotonic()
    try:
        if not src.open(lambda kind, h=0: None):
            say("CHECK: events arrive: NO, Windows gave no hooks")
            return False
        src.front(run.hwnd)
        while src.since(run.hwnd) is None and time.monotonic() - t < 12:
            run.nap(0.05)
        heard = src.since(run.hwnd)
        say("the page's own events: " + (f"listening after {heard - t:.1f} s" if heard else "NOT listening"))
        took, d = look(run, see)                         # as the map does: a page builds its list when it is read first
        if not d.ok or "trial page" not in d.text:
            say(f"CHECK: NOT PROVEN, our page couldn't be read: {d.text[:200]}")
            return False
        say(f"our page was read in {took:.0f} ms")
        run.nap(1.5)
        firsts, quiet = {"page": [], "window": []}, []
        for n in (1, 2, 3):
            run.nap(1.0)
            t0 = time.monotonic()
            quiet.append(sum(at > t0 - 1.0 for at, _, _ in src.came))
            run.change(n)
            while time.monotonic() - t0 < EVENT_S:
                run.nap(0.02)
                got = [e for e in list(src.came) if e[0] > t0]
                if {"page", "window"} <= {by for _, by, _ in got}:
                    break
                if got and time.monotonic() - got[0][0] > 1.0:
                    break                                # the other kind doesn't come
            for by, all_ in firsts.items():
                first = min((at for at, b, _ in got if b == by), default=None)
                if first is not None:
                    all_.append(1000 * (first - t0))
            if not got:
                run.change(n, f"Jarvis trial {run.mark} changed")
                run.nap(1.5)
                from jarvis.winfocus import top_windows
                moved = any(h == run.hwnd and t.count("changed") for h, _, t in top_windows())
                say(f"change {n}: no event" + ("" if moved else "; the page itself didn't change either"))
        any_ = max(len(x) for x in firsts.values())
        say(f"CHECK: events arrive: {'YES' if any_ == 3 and heard else 'NO'}"
            f"{'' if heard else ' (the page itself is not heard, so the map would not trust it)'}, for {any_} of 3 changes; " + "; ".join(
            f"{what} {len(firsts[by])} of 3" + (f" (after {statistics.median(firsts[by]):.0f} ms, up to 500 of them the "
                                               f"page's own wait)" if firsts[by] else "")
            for by, what in (("page", "the page's own events"), ("window", "Windows' events"))) +
            f"; in the quiet second before a change came {max(quiet)} at most")
        return any_ == 3 and heard is not None
    finally:
        src.close()


def cost(run: Run) -> bool:
    import psutil

    from jarvis import control_watch as wt
    pc, world, see = parts(run)
    say, me, n = run.say, psutil.Process(), [100]

    def memory() -> float:
        m = me.memory_info()
        return getattr(m, "private", m.rss) / 2 ** 20

    def spend(seconds: float, each=lambda: None) -> tuple[float, float]:
        """The CPU of the browser and of this script, in % of one core, while the page changes now and then."""
        run.may()
        job = run.job
        t, b, own, last = time.monotonic(), job.cpu_s(), time.process_time(), time.monotonic()
        while time.monotonic() - t < seconds:
            run.nap(0.25)
            each()
            if time.monotonic() - last >= CHANGE_S:
                last, n[0] = time.monotonic(), n[0] + 1
                run.change(n[0])
        took = time.monotonic() - t
        return 100 * (job.cpu_s() - b) / took, 100 * (time.process_time() - own) / took

    def times(ahead) -> dict:
        out, bad = {"look": [], "elements": []}, 0
        for name, took in out.items():
            for _ in range(run.a.times):
                see.drop()
                ahead()
                ms, d = look(run, see, name)
                took.append(ms)
                bad += not d.ok
        if bad:
            say(f"{bad} looks gave nothing")
        return {k: statistics.median(v) for k, v in out.items()}

    def spoken():
        see.prewarm()
        run.nap(1.5)
    never = spend(BASE_S)
    say(f"CPU before anything was read: browser {never[0]:.1f}%, this script {never[1]:.1f}% of one core")
    nothing, today = times(lambda: None), times(spoken)
    off = spend(BASE_S)
    say(f"CPU after reading, without the map: browser {off[0]:.1f}%, this script {off[1]:.1f}%")
    before = memory()
    world.watch()
    live = world.map
    if live is None:
        say("NO events from Windows here, so there is no map")
        world.stop()
        return False
    try:
        mapped = times(lambda: (run.nap(1.5), spoken()))
        for name in ("look", "elements"):
            say(f"{name:9} from nothing {nothing[name]:5.0f} ms, as today {today[name]:5.0f} ms, with the map "
                f"{mapped[name]:5.0f} ms: saves {today[name] - mapped[name]:.0f} ms")
        ages, tops, was, busy = [], [before, memory()], dict(live.counts), live.busy_s

        def each():
            ages.append(live.fresh())
            if not len(ages) % 8:
                tops.append(memory())
        changed, t = n[0], time.monotonic()
        on = spend(MAP_S, each)
        took = time.monotonic() - t
        got = {k: v - was[k] for k, v in live.counts.items()}
        good = [x for x in ages if x >= 0]
        say(f"CPU with the map for {took:.0f} s: browser {on[0]:.1f}% (the map costs it {on[0] - off[0]:+.1f}, against never "
            f"read {on[0] - never[0]:+.1f}), this script {on[1]:.1f}% (the map {on[1] - off[1]:+.1f}); reading takes "
            f"{100 * (live.busy_s - busy) / took:.1f}% of the time, the limit is {100 * wt.CPU:.0f}%")
        say(f"memory of this script: {before:.0f} MB before the map, {tops[1]:.0f} at its start, {tops[-1]:.0f} at the end, "
            f"{max(tops):.0f} at most")
        say(f"the map's age {statistics.median(good) if good else -1:.0f} ms in the middle, {max(good, default=-1)} at most; "
            f"not to be trusted {100 * (len(ages) - len(good)) / max(1, len(ages)):.0f}% of the time")
        say(f"{n[0] - changed} changes of the page brought {got['events']} events, {got['lists']} lists, {got['pages']} page "
            f"reads, {got['storms']} storms")
        return got["events"] > 0 and got["pages"] > 0 and live.live
    finally:
        world.stop()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="only prove that events arrive")
    ap.add_argument("--browser", default="")
    ap.add_argument("--out", default=str(ROOT / "data" / "control_watch_time.txt"))
    ap.add_argument("--away", type=float, default=30.0, help="so many seconds nobody may have used the PC")
    ap.add_argument("--size", type=int, default=60, help="paragraphs on the page")
    ap.add_argument("--times", type=int, default=3)
    a = ap.parse_args()
    say = Log(Path(a.out))
    code = CANT
    try:
        if sys.platform != "win32":
            say("this needs Windows")
            return code
        from jarvis.config import DEFAULTS
        a.browser = a.browser or DEFAULTS["general"]["browser"]
        if not Path(a.browser).is_file():
            say("no browser there; pass --browser")
            return code
        log = logging.getLogger("jarvis")
        log.setLevel(logging.INFO)
        log.addHandler(Said(say))
        log.propagate = False
        threading.excepthook = lambda e: say(f"a thread ended by itself: {e.exc_type.__name__}")
        say(f"start, {time.strftime('%Y-%m-%d')}, {'the check only' if a.check else 'the check, then the cost'}")
        run = Run(a, say)
        run.go()
        code = run.code
    except BaseException as e:                           # also Ctrl+C: the job ends the browser with this script
        code = WRONG
        say(traceback.format_exc() if isinstance(e, Exception) else f"stopped by {type(e).__name__}")
    finally:
        say(f"END, exit code {code}, " + {GOOD: "good", WRONG: "something is not right", CANT: "it can't run here",
                                         STOPPED: "stopped for the owner", LATE: "too slow"}[code])
    return code


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)                                       # a thread that hangs in a Windows call can't keep it open
