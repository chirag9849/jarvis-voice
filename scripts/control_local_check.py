"""How well does a model on this PC run control mode? Plays the made-up talks (as
scripts/control_talk_check.py does, on the made-up PC) with a llama-server of its own
(2026-12-22). Free: Claude is never asked, no key is read.

    .venv\\Scripts\\python scripts\\control_local_check.py models\\Qwen3.5-9B-Q4_K_M.gguf

    --server FILE        another llama-server (a newer build); Jarvis's own stays as it is
    --config FILE        his config.toml, when this folder has none (his games list, his server)
    --server-arg=ARG     one more argument for it, as often as needed (--server-arg=--swa-full)
    --layers N           layers on the graphics card (default 99 = all; 0 = processor only)
    --context N          default 16384
    --scenes FILE ...    default: every tests/control_talk_scenes*.json
    --only a,b           only these scenes or room lines
    --tools FORM         the tool list for the model: compact (default), short, full
    --plan               it first writes what he wants in plain English, then the calls
    --out DIR            default data/control_local

It first tries whether that llama-server starts and sees the graphics card, and says so if not.
It writes DIR/<model>.<time>.json (every turn and every request) and .txt (the same in short).
They hold numbers and the made-up scenes' lines, nothing of the owner's.

It touches nothing: not his windows, microphone or sound, not the running Jarvis or its
servers. It doesn't start while a game runs or when the graphics card has too little free
memory, and stops at once, server first, when a game starts. The server is a child on a free
port; it is stopped by its process id, and Windows ends it with this script. If it dies by
itself it is started once more after a minute; the talk that this broke is counted apart
("server died"), neither right nor wrong. A second time ends the run.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import control_local_causes, control_talk_check as talks  # noqa: E402

SPARE_MB = 1500                # for the context, and what the screen needs meanwhile
REST_S = 60.0                  # a card that hung gets this long before the server starts again
WAIT_S = 600.0                 # nothing is cut off here: slow answers are counted
_DEVANAGARI = re.compile("[\u0900-\u097f]")
# Small words that show a line is Hindi in Latin letters; those that are English too are left out.
_HINDI = frozenset("""hai hain ho hoga hun hoon tha thi ka ki ke ko se mein mai pe par wala wali wale yeh ye
woh wo voh usko isko inko unko uska iska inka unka isme usme inme kya kyun kyu kaun kaunsi kaunsa kahan kab
kaise kitna kitne kitni mujhe mera meri mere apna apni apne nahi nahin aur bhi zara jara abhi phir fir sab
saare saari sabse kar karo karna karde kardo karke khol kholo khola band dikha dikhao dikhana laga lagao
lagaa chala chalao chalo chal rakh rakho likh likho bhar hata hatao bata batao bol sun suno padh padho
dhoondh dhundo khatam theek thik accha acha bas haan han pehla pehle pehli doosra dusra dusri teeno dono
aakhri yahan wahan wahi wohi jo jisme jab tab agar lekin kuch ek ab yaar bhai na de do dena daal dal bana
banao badal badha ghata kam zyada jyada awaaz gaana gaane baad saath liye wapas dobara""".split())
_SURE = frozenset("""hai hain mein mujhe nahi nahin karo karna kardo karke thoda thodi arre chalo chalao yeh woh
kya kahan kitna kitne zara yaar haan dikha dikhao khol kholo laga lagao bata batao hatao""".split())


class Stopped(Exception):
    """The run ends here: a game started, or the server is gone."""


def language(text: str) -> str:
    """Which kind of line it is: the doubt about small models is Hindi in Latin letters."""
    if _DEVANAGARI.search(text or ""):
        return "Hindi in its own script"
    words = re.findall(r"[a-z]+", str(text or "").lower())
    hits = [w for w in words if w in _HINDI and w not in ("do", "par", "sun", "bol", "tab", "kam", "han")]
    return "Hindi in Latin letters" if len(hits) >= 2 or _SURE & set(words) or \
        hits and len(hits) * 3 >= len(words) else "English"


# ---- who plays Claude: the local model, timed ---------------------------------------------------

class Timed(talks.RealWire):
    """LocalWire with each request noted. (A RealWire for Talk: a mind that is not told the
    answers, so the made-up hands ask and refuse as on his PC.)"""

    one_try = True                               # each answer is measured, none is asked for twice

    def __init__(self, wire, died=lambda wait_s: False, again=lambda: None):     # nothing of RealWire's: no key, no client
        self.wire, self.usd, self.halt = wire, 0.0, None
        self.died, self.again, self.deaths = died, again, 0      # did its server end? start it once more
        self.sends: list[dict] = []

    def send(self, req, emit, stopped):
        if self.halt is not None:
            raise self.halt
        from jarvis import control_local
        first = control_local._turn(req)[0]["content"]
        words = first if isinstance(first, str) else first[0].get("text", "")
        one = {"at": time.monotonic(), "words": words.split("\n")[0]}
        self.sends.append(one)
        before = len(self.wire.asked)

        def seen(call):
            one["last"] = time.monotonic()
            one.setdefault("first", one["last"])
            emit(call)
        try:
            return self.wire.send(req, seen, stopped)
        finally:
            one["end"], one["dropped"] = time.monotonic(), stopped.is_set()
            mine = [a for a in self.wire.asked[before:] if a["at"] >= one["at"]]
            one.update({k: v for a in mine[:1] for k, v in a.items() if k not in ("at", "who")})
            if self.halt is None and self.died(3.0 if one.get("bad") == "down" else 0.0):
                self._died(one)

    def _died(self, one: dict) -> None:
        self.deaths += 1
        one["died"] = True
        if self.deaths > 1:
            self.halt = Stopped("llama-server ended by itself twice")
            return
        try:
            self.again()
        except Exception as e:
            self.halt = Stopped(f"llama-server ended by itself and did not start again ({type(e).__name__})")


class Run(talks.Run):
    """The practice runner, with the model's own numbers beside every turn."""
    broken = None                                # the talk in which the server died

    def _row(self, item, i, turn, verdict, why, task, t0, note="", kind="") -> None:
        super()._row(item, i, turn, verdict, why, task, t0, note, kind)
        turns = item.get("turns") or [turn]
        if any(s.get("died") and not s.get("told") for s in self.wire.sends):
            self.broken = item.get("id")
            for s in self.wire.sends:
                s["told"] = True
        if self.broken == item.get("id"):        # what came after it in this talk is no fair turn either
            self.rows[-1].update(verdict="died", why="server died")
        others = {t["say"].split("\n")[0] for t in turns} - {turn["say"].split("\n")[0]}
        mine = [s for s in self.wire.sends if not s.get("of") and s["at"] >= task["at"] and
                s["words"] not in others]
        row = self.rows[-1]
        e = turn.get("expect")
        row.update(expect=e if isinstance(e, list) else [e] if isinstance(e, dict) else [{"nothing": True}],
                   language=language(turn["say"]), requests=len(mine), first_ms=None, last_ms=None)
        for s in mine:
            s["of"] = f"{item.get('id')} #{i + 1}"
        firsts, lasts = [s["first"] for s in mine if "first" in s], [s["last"] for s in mine if "last" in s]
        if firsts:
            row["first_ms"] = round((min(firsts) - task["at"]) * 1000)
            row["last_ms"] = round((max(lasts) - task["at"]) * 1000)
        # He talks over a task that is slowed down on purpose: no measure of the model.
        row["over"] = turn.get("when") == "during" or \
            i + 1 < len(turns) and turns[i + 1].get("when") == "during"


# ---- the report -----------------------------------------------------------------------------------

def spread(values: list) -> dict | None:
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    return {"n": len(v), "median": round(statistics.median(v)), "9 in 10": round(v[min(len(v) - 1, int(len(v) * 0.9))]),
            "worst": round(v[-1])}


def tally(rows: list[dict], key: str) -> dict:
    out: dict[str, list[int]] = {}
    for r in rows:
        g = out.setdefault(r[key], [0, 0])
        g[0] += r["verdict"] == "pass"
        g[1] += 1
    return dict(sorted(out.items()))


def summary(rows: list[dict], sends: list[dict], meta: dict, slow_s: float) -> dict:
    lost, rows = sum(r["verdict"] == "died" for r in rows), [r for r in rows if r["verdict"] != "died"]
    whole = [s for s in sends if not s.get("dropped") and not s.get("died")]
    bad: dict[str, int] = {}
    for s in whole:
        if s.get("bad") or s.get("why"):
            k = s.get("bad") or s["why"]
            bad[k] = bad.get(k, 0) + 1
    firsts = [(s["first"] - s["at"]) * 1000 for s in whole if "first" in s]
    timed = [r for r in rows if not r.get("over")]
    gone = {s.get("of") for s in whole if s.get("doubt") or s.get("bad") or
            slow_s and "first" in s and s["first"] - s["at"] > slow_s}
    shares: dict[str, list[int]] = {"local": [0, 0], "claude": [0, 0]}
    for r in rows:
        g = shares["claude" if f"{r['id']} #{r['turn']}" in gone else "local"]
        g[0] += r["verdict"] == "pass"
        g[1] += 1
    doubts: dict[str, int] = {}
    for s in whole:
        if s.get("doubt"):
            doubts[s["doubt"]] = doubts.get(s["doubt"], 0) + 1
    return {**meta, "server_died": lost, "turns": [sum(r["verdict"] == "pass" for r in rows), len(rows)],
            "by_kind": tally(rows, "kind"), "by_language": tally(rows, "language"),
            "requests": len(whole), "bad_replies": bad, "local_first": shares, "doubts": doubts, "calls": sum(s.get("calls") or 0 for s in whole),
            "slow": sum(ms > slow_s * 1000 for ms in firsts), "slow_s": slow_s,
            "first_decision_ms": spread([r.get("first_ms") for r in timed]),
            "last_decision_ms": spread([r.get("last_ms") for r in timed]),
            "request_first_call_ms": spread(firsts),
            "prompt_tokens": spread([s.get("prompt") for s in whole]),
            "cached_tokens": spread([s.get("cached") for s in whole]),
            "read_tokens": spread([s["prompt"] - s["cached"] for s in whole
                                   if s.get("prompt") is not None and s.get("cached") is not None]),
            "written_tokens": spread([s.get("out") for s in whole]),
            "thought_chars": sum(s.get("thought") or 0 for s in whole)}


def as_text(s: dict, rows: list[dict]) -> str:
    def line(name: str, v, unit: str = "") -> str:
        return f"{name}: not measured" if not v else \
            f"{name}: median {v['median']:,}{unit}, 9 in 10 within {v['9 in 10']:,}{unit}, worst {v['worst']:,}{unit}"

    def table(got: dict) -> list[str]:
        return [f"  {k:<28} {a} of {b}" for k, (a, b) in got.items()]
    out = [f"Control mode on {s['model']} (llama-server {s['build']})", f"Run: {s['ended']}",
           f"Turns right: {s['turns'][0]} of {s['turns'][1]}" +
           (f" (and {s['server_died']} not counted: server died)" if s.get("server_died") else ""), "", "By language:", *table(s["by_language"]), "",
           "By kind of scene:", *table(s["by_kind"]), "",
           f"Requests: {s['requests']}, with {s['calls']} valid calls. Bad replies: " +
           (", ".join(f"{k} {n}" for k, n in s["bad_replies"].items()) or "none"),
           line("His last word to the first decision", s["first_decision_ms"], " ms"),
           line("... to the last decision", s["last_decision_ms"], " ms"),
           line("One request to its first call", s["request_first_call_ms"], " ms"),
           f"Requests over {s['slow_s']:g} s (with local_first Claude takes them): {s['slow']}",
           "With local_first {0[1]} turns stay here ({0[0]} of them right) and {1[1]} go to Claude ({1[0]} of those "
           "were right here too): {2}".format(s["local_first"]["local"], s["local_first"]["claude"], ", ".join(
               f"{k} {n}" for k, n in s["doubts"].items()) or "none"),
           line("Prompt, tokens", s["prompt_tokens"]), line("... from the cache", s["cached_tokens"]),
           line("... read anew", s["read_tokens"]), line("Written, tokens", s["written_tokens"]),
           f"Fixed part: {s.get('fixed_tokens')} tokens, read in {s.get('prime_ms')} ms. Loading: {s.get('load_ms')} ms",
           f"Graphics memory: {s.get('gpu_mb')} MB" if s.get("gpu_mb") is not None else "Graphics memory: not measured",
           "Times are from the end of his words as text: hearing them is not in it."]
    if s.get("thought_chars"):
        out.append(f"It still thinks before it answers ({s['thought_chars']:,} characters): that costs time.")
    for why, wrong in control_local_causes.causes([r for r in rows if r["verdict"] != "died"]).items():
        out += ["", f"Wrong, {why}: {len(wrong)}"]
        for r in wrong:
            did = ", ".join(t["name"] for t in r["tools"]) or r["got"] or "nothing"
            out.append(f"- {r['id']} #{r['turn']} ({r['kind']}) \"{r['say'][:90]}\": {r['why'][:200]} [did: {did}]")
    return "\n".join(out) + "\n"


# ---- the server and what may run beside it ----------------------------------------------------------

def ask_server(exe: Path, arg: str) -> tuple[int, str]:
    """(exit code, what it said) of one short run that loads no model."""
    if sys.platform == "win32":                  # a missing file is an exit code, not a box on his screen
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x8003)
    try:
        got = subprocess.run([str(exe), arg], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if
                             sys.platform == "win32" else 0)
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, type(e).__name__
    return got.returncode, got.stdout + got.stderr


def try_server(exe: Path, card: bool) -> tuple[str, str, str]:
    """(what is wrong with it, or "", its build, the graphics cards it sees)."""
    code, said = ask_server(exe, "--version")
    build = re.search(r"version: .*", said)
    if code or build is None:
        why = "a file it needs is missing beside it" if code & 0xffffffff == 0xc0000135 else \
            " ".join(said.split())[:300] or "it said nothing"
        return f"this llama-server does not start (exit code {code & 0xffffffff:#x}): {why}", "", ""
    code, said = ask_server(exe, "--list-devices")
    seen = [x.strip() for x in said.partition("Available devices")[2].splitlines()[1:]
            if re.match(r"\s+\w+: ", x)]
    if card and not seen:
        return "this llama-server starts, but it does not see the graphics card (its CUDA files are missing, " \
               "or the driver is too old for them)", build.group().strip()[:120], ""
    return "", build.group().strip()[:120], "; ".join(seen)


def no_thinking(help_text: str) -> list[str]:
    """This build's own switch, beside the one each request sends to the model's template."""
    if re.search(r"--reasoning \[", help_text):
        return ["--reasoning", "off"]
    return ["--reasoning-budget", "0"] if "--reasoning-budget" in help_text else []


def gone(server, wait_s: float) -> bool:
    """Did it end by itself? Its connection breaks a moment before its process is over: wait_s."""
    end = time.monotonic() + wait_s
    while server.proc.poll() is None:
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)
    return True


def only_ours(port: int) -> None:
    """While it plays, nothing here may talk to anything but its own server."""
    def hook(event, args):
        if event == "socket.connect" and talks._guard["on"] and \
                (not isinstance(args[1], tuple) or args[1][:2] != ("127.0.0.1", port)):
            raise PermissionError("blocked in the local check: only its own server")
    sys.addaudithook(hook)


def watch_games(stop, cfg: dict) -> str:
    """The game that runs now, or "". From here on stop(name) is called when one starts."""
    from jarvis import games
    games.configure(cfg)
    games.start(lambda name: name and stop(name))
    end = time.monotonic() + 4                   # its second look has the graphics counters
    while time.monotonic() < end:
        if games.gpu_game():
            break
        time.sleep(0.2)
    return games.gpu_game() or ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--server-arg", action="append", default=[])
    ap.add_argument("--layers", default="99")
    ap.add_argument("--context", type=int, default=16384)
    ap.add_argument("--scenes", type=Path, nargs="+")
    ap.add_argument("--only", default="")
    ap.add_argument("--tools", choices=("compact", "short", "full"), default="compact")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--slow", type=float, default=4.0, help="count requests with no call after this many seconds")
    ap.add_argument("--need-mb", type=int, help="graphics memory that must be free (default: the file and 1,500)")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "control_local")
    a = ap.parse_args(argv)
    import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
    from jarvis import (control_allow, control_brain, control_live, control_local,  # noqa: F401
                        control_risky, control_talk, passwords, tools, typer)       # (before the guard)
    from jarvis.config import load_config
    from jarvis.idlereplay import free_gpu_mb
    his = a.config or ROOT / "config.toml"
    if a.config and not his.is_file():
        ap.error(f"no {his}")
    settings = load_config(his)
    exe = a.server or Path((settings.get("llm") or {}).get("server_exe") or "")
    exe, model = (p.absolute() if p.exists() else his.absolute().parent / p for p in (exe, a.model))
    files = a.scenes or sorted((ROOT / "tests").glob("control_talk_scenes*.json"))
    try:
        sets = [json.loads(f.read_text(encoding="utf-8")) for f in files]
        for d in sets:
            talks.check(d)
    except (OSError, ValueError, talks.BadFile) as e:
        print(f"Stopped before anything was started: {e}")
        return 2
    for what, p in (("llama-server", exe), ("model", model)):
        if not p.is_file():
            print(f"Not started: no {what} at {p}")
            return 2
    ended, server, wire = threading.Event(), None, None

    def halt(name: str) -> None:                 # the server first: the card is free at once
        ended.set()
        if server is not None and server.proc is not None:
            server.proc.kill()
        if wire is not None:
            wire.halt = Stopped(f"{name} started")
    game = watch_games(halt, settings)
    if game:
        print(f"Not started: {game} is running.")
        return 4
    wrong, build, card = try_server(exe, a.layers != "0")
    if wrong:
        print(f"Not started: {wrong}. {build}")
        return 5
    free, need = None, a.need_mb or model.stat().st_size // 2 ** 20 + SPARE_MB
    if a.layers != "0":
        free = free_gpu_mb()
        if free is None or free < need:
            print(f"Not started: {'the graphics card could not be read' if free is None else f'{free:,} MB of graphics memory are free'}"
                  f", {need:,} MB are needed. Close something, or give fewer --layers with --need-mb.")
            return 4
    more = [*no_thinking(ask_server(exe, "--help")[1]), *a.server_arg]
    print(f"llama-server {build}\nGraphics card it sees: {card or 'none'}\nMore arguments: {' '.join(more) or 'none'}")
    a.out.mkdir(parents=True, exist_ok=True)
    name = f"{model.stem}.{time.strftime('%m%d-%H%M%S')}"
    runs: list[Run] = []
    cfg = {"server_exe": str(exe), "model_path": str(model), "context": a.context, "gpu_layers": a.layers,
           "extra_args": [*more, "--log-file", str(a.out / f"{name}.server.log")], "start_s": 300}
    if sys.platform.startswith("linux"):         # Windows: a job that ends it with this script
        cfg["run_with"] = ["setpriv", "--pdeathsig", "KILL"]
    meta = {"model": model.name, "build": build, "card": card, "arguments": more, "context": a.context,
            "layers": a.layers, "tools": a.tools, "plan": a.plan, "ended": "to the end"}
    code = 0
    try:
        text = {"now": ""}
        server = control_local.ControlServer(cfg, lambda: text["now"])

        def again() -> None:                     # the guard is off meanwhile: it forbids starting anything
            print(f"llama-server ended by itself. Once more in {REST_S:.0f} s.")
            talks.unguard()
            try:
                if ended.wait(REST_S):
                    raise RuntimeError("a game started")
                server.start(warm=False, cancel=ended)
                server.prime(120)
            finally:
                talks.guard([a.out], net=True)
        wire = Timed(control_local.LocalWire(lambda: server.url, None, "local", None, a.tools, gaming=lambda: None,
                                             plan=a.plan), lambda wait_s: gone(server, wait_s), again)
        t0 = time.monotonic()
        server.start(warm=False, cancel=ended)
        meta["load_ms"] = round((time.monotonic() - t0) * 1000)
        conv = talks.Talk({}, wire).conv
        req = {"system": conv.system, "tools": conv.tools}
        text["now"], t0 = wire.wire.fixed(req), time.monotonic()
        meta["fixed_tokens"] = server.prime(WAIT_S)
        meta["prime_ms"] = round((time.monotonic() - t0) * 1000)
        if free is not None:
            left = free_gpu_mb()
            meta["gpu_mb"] = None if left is None else free - left
        control_brain.CALL_S = control_brain.FIRST_S = WAIT_S
        only_ours(server.cfg["port"])
        for f, data in zip(files, sets):
            print(f"\n{f.name}")
            run = Run(data, wire, a.out / f"{name}.rows.jsonl", only=a.only)
            runs.append(run)
            talks.guard([a.out], net=True)
            try:
                run.play()
            finally:
                talks.unguard()
                run.close()
            if wire.halt is not None:
                raise wire.halt
    except (Stopped, RuntimeError, talks.BadFile, OSError) as e:
        meta["ended"] = f"stopped early: {e}"
        print(f"Stopped: {e}")
        code = 3
    except KeyboardInterrupt:
        meta["ended"] = "stopped by hand"
        code = 3
    finally:
        talks.unguard()
        if server is not None:
            server.stop()
        from jarvis import games
        games.stop()
    rows = [r for run in runs for r in run.rows]
    if not rows:
        print(f"Nothing was played. What llama-server said: {a.out / (name + '.server.log')}")
        return code or 3
    got = summary(rows, wire.sends, meta, a.slow)
    report = as_text(got, rows)
    zero = wire.sends[0]["at"] if wire.sends else 0.0
    for s in wire.sends:
        for k in ("at", "first", "last", "end"):
            if k in s:
                s[k] = round(s[k] - zero, 3)
    (a.out / f"{name}.json").write_text(json.dumps({"summary": got, "turns": rows, "requests": wire.sends},
                                                   ensure_ascii=False, indent=1), encoding="utf-8")
    (a.out / f"{name}.txt").write_text(report, encoding="utf-8")
    (a.out / f"{name}.rows.jsonl").unlink(missing_ok=True)
    print("\n" + report + f"\nSaved: {a.out / (name + '.txt')} and .json")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
