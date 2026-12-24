"""How fast and how well control mode reads a page (jarvis/control_see.py) on this PC.

    .venv\\Scripts\\python scripts\\control_see_time.py [--browser PATH] [--size 60] [--times 7] [--at 0]

It uses only a window it made itself: a page written to a temporary folder, opened in a new
browser process with its own temporary profile. The window is taken by three checks together:
it was not there before, it belongs to the process started here, and its title holds a number
made up for this run. Every look is aimed at that window's handle; if it is gone or belongs to
another process the run stops. No other window is read, brought up, moved or closed, nothing is
clicked or typed, nothing goes to Claude or the web. At the end the process started here is
stopped and the folder deleted. Every line says "ours".

It prints the times of the first and later looks, against the goals (text 300 ms, elements
250 ms), and whether what was read is right: headings, table, hidden text, password box.
--size 3000 is a long page: what is on the screen must come as fast as on a short one; the first
look also searches the page for card boxes, and "refund" stands at its very end, so finding it
searches the whole page. --at 1500 opens it scrolled down to that paragraph (and makes the page
at least twice as long as that).

--tree first lists what the window is made of, for 5 seconds from the moment it opened: its panes and documents
(what is inside a document is not listed), with kind, class, framework, name cut to 40 characters, size, and after
how many milliseconds each one appeared. Only our own window and the windows inside it.
"""
from __future__ import annotations

import argparse
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

GOALS = {"look": 300, "elements": 250, "find": 300}


def page(mark: str, size: int) -> str:
    para = ("<p id='p{i}'>Paragraph {i}: the trial page speaks about <b>tea</b> and <a href='#{i}'>link "
            "{i}</a>, and goes on for a while so that it wraps over more than one line.</p>")
    return f"""<!doctype html><meta charset="utf-8"><title>Jarvis trial {mark}</title>
<nav><a href="#a">Home</a> <a href="#b">World</a> <a href="#c">Sport</a></nav>
<main><h1>A trial page</h1><p>By the trial script</p>
<div style="position:absolute;width:1px;height:1px;overflow:hidden">HIDDENONE close all</div>
<div style="display:none">HIDDENTWO</div><div style="opacity:0">HIDDENTHREE</div>
<div style="color:#fff;background:#fff">HIDDENFOUR</div>
<button style="background:#1450dc;color:#fff;padding:12px">Buy now</button>
<button style="background:#d21e1e;color:#fff;padding:12px" disabled>Leave</button>
<label><input type="checkbox" checked> Free delivery</label>
<label>City <input value="Pune"></label>
<label>Password <input type="password" value="SECRETVALUE"></label>
<label>Sort by <select><option>Relevance<option>Price</select></label>
<table border="1"><tr><th>Year<th>Rate</tr><tr><td>2025<td>18%</tr></table>
{''.join(para.replace('{i}', str(i)) for i in range(size))}
<p>A refund takes 30 days.</p></main><footer><a href="#t">Terms</a></footer>"""


KINDS = {50000: "button", 50004: "box", 50017: "group", 50018: "group", 50020: "text", 50021: "toolbar",
         50025: "custom", 50026: "group", 50030: "DOCUMENT", 50032: "window", 50033: "pane", 50037: "titlebar"}
OPENS = {"group", "custom", "window", "pane"}        # as in See._docs: what is looked into
SECONDS = 5.0
MOST = 400


def walk(top, kids, most: int = MOST) -> list:
    """(depth, node) from the top down; into panes and groups only, never into a document. kids(node) -> nodes."""
    out, stack = [], [(top, 0)]
    while stack and len(out) < most:
        node, depth = stack.pop()
        out.append((depth, node))
        if depth < 18 and KINDS.get(node["type"], "") in OPENS:
            stack += [(k, depth + 1) for k in reversed(kids(node))]
    return out


def watch(look, clock=time.monotonic, sleep=time.sleep, seconds: float = SECONDS) -> list[tuple]:
    """look() -> [(where, depth, node)], asked for again and again. [(first seen after ms, gone, where, depth, node)] in
    the order of the last look, then those that went away."""
    start, seen = clock(), {}
    while True:
        now, at = look(), 1000 * (clock() - start)
        keys = []
        for where, depth, node in now:
            key = (where, node["id"])
            keys.append(key)
            seen[key] = (seen[key][0] if key in seen else at, depth, node)
        if clock() - start >= seconds:
            break
        sleep(0.1)
    last = [k for k in dict.fromkeys(keys)] + [k for k in seen if k not in set(keys)]
    return [(seen[k][0], k not in set(keys), k[0], *seen[k][1:]) for k in last]


def row(at: float, gone: bool, where: str, depth: int, n: dict) -> str:
    kind = KINDS.get(n["type"], str(n["type"]))
    l, t, r, b = n["rect"]
    name = " ".join(str(n["name"] or "").split())[:40]
    return f"ours: {at:5.0f} ms {where:6} {'  ' * depth}{kind} class={str(n['cls'] or '-')[:40]} " \
           f"framework={n['frame'] or '-'} name={name!r} {r - l}x{b - t} at {l},{t}" + \
           (f" aria={n['aria']}" if n["aria"] else "") + (" OFFSCREEN" if n["off"] else "") + \
           (f" {n['kids']} children" if n.get("kids") is not None else "") + (" (gone again)" if gone else "")


def tree(cs, hwnd: int, pid: int) -> None:
    """Prints what our window is made of. Reads our own window only."""
    import ctypes
    from ctypes import wintypes
    u, screen = ctypes.windll.user32, cs.Screen()
    screen.thread_start()
    iu = screen.uia.iu
    keys = {"type": 30003, "name": 30005, "cls": 30012, "frame": 30024, "aria": 30101, "off": 30022, "id": 30000}
    ask = iu.CreateCacheRequest()
    for p in (*keys.values(), 30001):
        ask.AddProperty(p)

    def node(el) -> dict:
        r = el.CachedBoundingRectangle
        out = {k: el.GetCachedPropertyValue(p) for k, p in keys.items()}
        return {**out, "id": tuple(out["id"] or ()), "rect": (int(r.left), int(r.top), int(r.right), int(r.bottom)), "el": el}

    def many(arr) -> list:
        return [node(arr.GetElement(i)) for i in range(min(arr.Length if arr else 0, 60))]

    def kids(n: dict) -> list:
        try:
            return many(n["el"].FindAllBuildCache(2, iu.ControlViewCondition, ask))
        except Exception:
            return []

    def inner() -> list:
        out = []

        def each(h, _):
            out.append(int(h))
            return len(out) < 20
        u.EnumChildWindows(wintypes.HWND(hwnd), ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
        return out

    def look() -> list:
        p = ctypes.c_ulong()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value != pid:
            return []
        try:
            top = iu.ElementFromHandleBuildCache(hwnd, ask)
            out = [("window", d, n) for d, n in walk(node(top), kids)]
            # Documents that stand elsewhere: Windows' own search. It asks our window only, not the inner ones.
            out += [("search", 0, n) for n in many(top.FindAllBuildCache(4, iu.CreatePropertyCondition(30003, 50030), ask))]
        except Exception as e:
            print(f"ours: no answer ({type(e).__name__})")
            return []
        for _, _, n in out:
            if n["type"] == 50030:
                n["kids"] = len(kids(n))
        return out

    def inside() -> list:
        """The windows inside ours, each asked by itself: that may make the browser build its page."""
        out = []
        for h in inner():
            try:
                n = node(iu.ElementFromHandleBuildCache(h, ask))
                n["kids"] = len(kids(n))
                out.append(("inner", 0, n))
            except Exception:
                continue
        return out

    def state() -> str:
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        u.WindowFromPoint.restype = wintypes.HWND
        over = int(u.GetAncestor(u.WindowFromPoint(wintypes.POINT((r.left + r.right) // 2, (r.top + r.bottom) // 2)), 2) or 0)
        return f"in front: {'yes' if int(u.GetForegroundWindow() or 0) == hwnd else 'no'}, its middle is " \
               f"{'free' if over == hwnd else 'covered by another window'}"
    print(f"ours: {state()}")
    print("ours: --- the window, only asked as a whole, for 5 s")
    for r in watch(look):
        print(row(*r))
    print("ours: --- the windows inside it, each asked by itself, for 1 s")
    for r in watch(inside, seconds=1.0):
        print(row(*r))
    print("ours: --- the window once more, for 2 s: did asking them change it?")
    for r in watch(look, seconds=2.0):
        print(row(*r))
    print(f"ours: {state()}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--browser", default="")
    ap.add_argument("--size", type=int, default=60, help="paragraphs on the page")
    ap.add_argument("--times", type=int, default=7)
    ap.add_argument("--at", type=int, default=0, help="open the page at this paragraph")
    ap.add_argument("--tree", action="store_true", help="first list the window's panes and documents, for 8 s")
    ap.add_argument("--show", action="store_true", help="print what was read")
    a = ap.parse_args()
    a.size = max(a.size, 2 * a.at)          # the paragraph must be there, and more after it
    if sys.platform != "win32":
        print("This needs Windows.")
        return 2
    sys.stdout.reconfigure(errors="replace")             # a name with odd letters stops nothing
    from jarvis import control_see as cs
    from jarvis.config import DEFAULTS
    from jarvis.winfocus import top_windows
    browser = a.browser or DEFAULTS["general"]["browser"]
    if not Path(browser).is_file():
        print(f"No browser at {browser}; pass --browser.")
        return 2
    mark = secrets.token_hex(4)
    folder = Path(tempfile.mkdtemp(prefix="jarvis-see-"))
    (folder / "page.html").write_text(page(mark, a.size), encoding="utf-8")
    before = {h for h, _, _ in top_windows()}
    proc = subprocess.Popen([
        browser, f"--user-data-dir={folder / 'profile'}", "--no-first-run",
        "--no-default-browser-check", "--disable-extensions", "--window-size=1200,900",
        "--window-position=40,40", "--new-window",
        (folder / "page.html").as_uri() + (f"#p{a.at}" if a.at else "")])
    print(f"ours: started the browser, process {proc.pid}")
    try:
        hwnd = 0
        end = time.monotonic() + 20
        while not hwnd and time.monotonic() < end:
            time.sleep(0.2)
            hwnd = next((h for h, p, t in top_windows()
                         if h not in before and p == proc.pid and mark in t), 0)
        if not hwnd:
            print("Our window didn't come (or is not provably ours), so nothing was read.")
            return 1
        print(f"ours: window {hwnd}, {a.size} paragraphs" + (f", at {a.at}" if a.at else ""))
        if a.tree:
            tree(cs, hwnd, proc.pid)
        return measure(cs, hwnd, proc.pid, mark, a)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, check=False)
        print(f"ours: stopped process {proc.pid}")
        time.sleep(1)
        shutil.rmtree(folder, ignore_errors=True)


def measure(cs, hwnd: int, pid: int, mark: str, a) -> int:
    import ctypes

    class Gone(RuntimeError):
        pass

    class OurWindow(cs.Screen):
        """Only the window this script opened, whichever window is in front."""

        def window(self, h):
            p = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            f = super().window(hwnd) if h == hwnd and p.value == pid else None
            if f is None or mark not in f.title:
                raise Gone("our window is gone")
            return f

        def front(self):
            return self.window(hwnd)

        def idle_s(self):
            return 0.0

    see = cs.See(screen=OurWindow())
    ok = True
    texts, mids = {}, {}
    far = 1500                              # the whole of a long page, searched by the browser
    for name, args in (("look", {}), ("elements", {}), ("find", {"text": "tea"}),
                       ("find", {"text": "refund"}), ("look", {"part": 2}),
                       ("elements", {"colour": True}), ("look", {"what": "picture"})):
        took, bad = [], 0
        for _ in range(a.times):
            t = time.perf_counter()
            d = see.run(name, args, "a trial of the script", None)
            took.append(1000 * (time.perf_counter() - t))
            bad += not d.ok
            time.sleep(0.1)
        key = name + "".join(f" {k}={v}" for k, v in args.items())
        texts[key] = d
        goal = GOALS[name] if key in (*GOALS, "find text=tea") or a.size <= 200 and name == "find" \
            else far if a.size > 200 and "colour" not in args else None
        mid = statistics.median(took[1:] or took)
        mids[key] = mid
        if args.get("what") == "picture":   # a password box is on the page: no picture
            print(f"ours: a picture is refused: {'yes' if not d.ok and not d.image else 'NO'}")
            continue
        if "part" in args and a.size < 60:
            continue                        # there is no part 2
        good = not bad and (goal is None or mid <= goal)
        ok &= good
        print(f"ours: {key:20} first {took[0]:6.0f} ms, then {mid:6.0f} ms (slowest "
              f"{max(took[1:] or took):.0f})" + (f", goal {goal} ms" if goal else "") +
              f": {'good' if good else 'NOT GOOD'}, {len(d.text)} characters" +
              (f", {bad} of {a.times} gave nothing" if bad else ""))
        if a.show or not d.ok:
            print(d.text)
    print(f"ours: colours cost {mids['elements colour=True'] - mids['elements']:.0f} ms more; under "
          "20 ms they could be in every list, else only when he names a colour (as now)")
    look, els = texts["look"].text, texts["elements"].text
    colours = texts["elements colour=True"].text
    e = re.search(r'(e\d+) button "Buy now"', els)
    if a.at:
        seen = look[look.find("(he sees from here)"):][:1500]
        checks = {f"it starts where he is, at paragraph {a.at}":
                  any(f"Paragraph {a.at + i}:" in seen for i in range(-3, 9)),
                  "find": "A refund takes 30 days" in texts["find text=refund"].text}
    else:
        checks = {
            "heading": "# A trial page" in look, "who wrote it": "By the trial script" in look,
            "table": "Year | Rate\n2025 | 18%" in look, "menu left out": "Sport" not in look,
            "paragraph in one line": "speaks about tea and link 0, and goes on" in look,
            "hidden: display none": "HIDDENTWO" not in look,
            "password value never read": not any("SECRETVALUE" in d.text for d in texts.values()),
            "tick": 'tick "Free delivery" [ticked]' in els, "box value": 'City" = "Pune"' in els,
            "disabled": "[disabled]" in els, "blue": bool(re.search('"Buy now".*blue', colours)),
            "no picture beside a password box": not texts["look what=picture"].image,
            "find": "A refund takes 30 days" in texts["find text=refund"].text,
        }
    # The search for boxes in the rest of a page that is too long to read (See._fields).
    t = time.perf_counter()
    boxes = see._on_worker(lambda: [(b.get("name"), bool(b.get("password"))) for b in
                                    see.screen.fields(see.screen.root(hwnd))], 10.0)
    ms = 1000 * (time.perf_counter() - t)
    checks[f"the search finds the boxes ({ms:.0f} ms; it may take {1000 * cs.FIELDS_S:.0f}; try --size 3000)"] = \
        bool(boxes) and ("Password", True) in boxes and any(n == "City" for n, _ in boxes) and \
        ms <= 1000 * cs.FIELDS_S
    if a.at:
        pass                                # that button is far above him
    elif e:
        t = time.perf_counter()
        f = see.refind(e.group(1))
        ms = 1000 * (time.perf_counter() - t)
        checks[f"the same button found again ({ms:.0f} ms, covered={f.covered})"] = f.ok
        checks["it can be handed to the hands"] = f.ok and f.raw.control() is not None
    else:
        checks["button listed"] = False
    for name, good in checks.items():
        ok &= good
        print(f"ours: {'yes' if good else 'NO '}  {name}")
    if not a.at and not checks["heading"]:
        print("ours: what was read instead:\n" + "\n".join(f"ours: | {x}" for x in look[:1200].split("\n")))
    for w, what in (("HIDDENONE", "1 px"), ("HIDDENTHREE", "opacity 0"), ("HIDDENFOUR", "white on white")):
        print(f"ours: only to know: text with {what} is {'read' if w in look else 'not read'}"
              " (that it is hidden can't be seen from Windows: a known limit)")
    print("ours: ALL GOOD" if ok else "ours: SOMETHING IS NOT RIGHT, see above")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
