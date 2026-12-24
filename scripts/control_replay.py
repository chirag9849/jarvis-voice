"""Free practice of control mode with blind readers in Claude's place (2026-12-22): any file of
scenes, any set of switches, any copy of the code, several readers side by side.

    python scripts/control_replay.py start SCENES --out DIR [--set ledger=on,check=on] [--readers 3]
                                           [--tree FOLDER]
        Starts one run for each reader. DIR/r1/READ.txt, DIR/r2/READ.txt ... is all a reader gets.
    python scripts/control_replay.py next DIR/r1 [-]
        For the reader: shows the next request, or "ALL DONE". With - the reply to the last one shown is
        read from the standard input first. The rules and the tools are shown once, and again when they changed.
    python scripts/control_replay.py result DIR [DIR2 ...]
        Right and wrong for each, side by side, with what was sent (characters) and how often Claude was called.

Without --set it plays the code as it stands, also code that knows no switches (--tree). The scenes
are played by scripts/control_talk_check.py of that copy: made-up windows only, no paid call.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WAIT_S = 100.0                 # one "next" waits this long at most, then says so
READ = """You are the model inside a voice assistant for a PC. Below you get, one at a time, the requests it
would send you, and you answer each as that model would: only with the tools it lists, or with plain words.
Everything is made up; nothing real can happen. Use what stands in the request and nothing else: don't
open other files, don't look for the code, the scenes or the results. Answer at once, as a fast model does.

Get the first request:
    {next}
Answer it and get the next one (the reply on the standard input):
    {next} - <<'EOF'
    {{"calls": [{{"name": "TOOL", "args": {{}}}}]}}
    EOF
A reply is {{"calls": [...]}} (several calls in the order they are to run) or {{"text": "..."}}.
Go on until it says ALL DONE. "Nothing yet": run the first command again.
"""


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def start(a) -> int:
    tree, out = (a.tree or ROOT).resolve(), a.out.resolve()
    data = json.loads(a.scenes.read_text(encoding="utf-8"))
    ids = [(str(s["id"]), len(s.get("turns") or [1])) for s in [*(data.get("scenes") or []), *(data.get("room") or [])]
           if not a.only or str(s["id"]) in a.only.split(",")]
    if not ids:
        print("No scenes to play.")
        return 2
    if out.exists() and any(out.iterdir()):
        print(f"{out} isn't empty: give a new folder.")
        return 2
    shares: list[list] = [[] for _ in range(max(1, min(a.readers, len(ids))))]
    for id_, n in sorted(ids, key=lambda x: -x[1]):      # the same number of turns for each
        min(shares, key=lambda s: sum(k for _, k in s)).append((id_, n))
    runs = []
    for k, share in enumerate(shares, 1):
        d = out / f"r{k}"
        d.mkdir(parents=True)
        _write(d / "READ.txt", READ.format(next=f"python3 {Path(__file__).resolve()} next {d}"))
        cmd = [sys.executable, str(tree / "scripts/control_talk_check.py"), str(a.scenes.resolve()), "--brain-file",
               str(d / "ask"), "--out", str(d / "out.jsonl"), "--only", ",".join(i for i, _ in share)]
        if a.set:
            cmd += ["--set", a.set]
        with open(d / "log.txt", "w", encoding="utf-8") as log:
            runs.append((d, subprocess.Popen(cmd, cwd=tree, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                             start_new_session=True)))
        _write(d / "pid", str(runs[-1][1].pid))
    _write(out / "about.json", json.dumps({"scenes": str(a.scenes.resolve()), "set": a.set, "tree": str(tree)}))
    end = time.monotonic() + 30
    while time.monotonic() < end and any(p.poll() is None and not list((d / "ask").glob("*.request.json")) for d, p in runs):
        time.sleep(0.2)
    for d, p in runs:
        if p.poll() is not None:
            print(f"{d} didn't start: {(d / 'log.txt').read_text(encoding='utf-8')[-600:]}")
            return 2
        print(f"{d / 'READ.txt'}")
    print(f"{len(ids)} scenes, {sum(n for _, n in ids)} turns, switches: {a.set or 'none'}. Afterwards: "
          f"python3 {Path(__file__).resolve()} result {out}")
    return 0


def _alive(d: Path) -> bool:
    pid = (d / "pid").read_text().strip()
    try:
        return "control_talk_check" in Path(f"/proc/{pid}/cmdline").read_text()
    except OSError:
        return False


def _text(req: dict) -> str:
    """The messages as Claude sees them, without the wrapping."""
    lines = []
    for m in req["messages"]:
        parts = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        for b in parts:
            kind = b.get("type")
            if kind == "text":
                lines.append(f"[{m['role']}] {b['text']}")
            elif kind == "tool_use":
                lines.append(f"[you called] {b['name']} {json.dumps(b['input'], ensure_ascii=False)}")
            elif kind == "tool_result":
                c = b.get("content")
                c = c if isinstance(c, str) else " ".join(x.get("text") or f"({x.get('type')})" for x in c or [])
                lines.append(f"[result] {c}")
            else:
                lines.append(f"[{m['role']}: {kind}]")
    return "\n".join(lines)


def _rules(req: dict) -> str:
    system = req.get("system")
    system = system if isinstance(system, str) else "\n".join(b.get("text", "") for b in system or [])
    tools = "\n".join(json.dumps({k: t[k] for k in ("name", "description", "input_schema") if k in t}, ensure_ascii=False)
                      for t in req.get("tools") or [])
    return f"==== YOUR RULES\n{system}\n\n==== YOUR TOOLS\n{tools}\n"


def next_(a) -> int:
    d, shown = a.dir.resolve(), a.dir.resolve() / "shown"
    n = shown.read_text().strip() if shown.exists() else ""
    if a.reply:
        try:
            got = json.loads(sys.stdin.read())
            if not isinstance(got, dict) or not (isinstance(got.get("text"), str) or isinstance(got.get("calls"), list)
                                                 and all(isinstance(c, dict) and c.get("name") for c in got["calls"])):
                raise ValueError('neither "calls" nor "text"')
        except ValueError as e:
            print(f"That reply can't be read ({e}). Send it again.")
            return 1
        if not n or (d / f"ask/{n}.reply.json").exists():
            print("There is no open request for this reply. What comes next:")
        else:
            _write(d / f"ask/{n}.reply.json", json.dumps(got, ensure_ascii=False))
    end = time.monotonic() + WAIT_S
    while time.monotonic() < end:
        todo = [p for p in sorted((d / "ask").glob("*.request.json"))
                if not p.with_name(p.name.replace("request", "reply")).exists()]
        if todo:
            req = json.loads(todo[0].read_text(encoding="utf-8"))
            rules, old = _rules(req), d / "rules.txt"
            if not old.exists() or old.read_text(encoding="utf-8") != rules:
                _write(old, rules)
                print(rules)
            _write(shown, todo[0].name.split(".")[0])
            print(f"==== REQUEST {todo[0].name.split('.')[0]}\n{_text(req)}")
            return 0
        if not _alive(d):
            print("ALL DONE")
            return 0
        time.sleep(0.1)
    print("Nothing yet.")
    return 0


def result(a) -> int:
    for out in a.dirs:
        about = json.loads((out / "about.json").read_text(encoding="utf-8"))
        rows = [json.loads(x) for f in sorted(out.glob("r*/out.jsonl")) for x in f.read_text(encoding="utf-8").splitlines()]
        asks = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("r*/ask/*.request.json")]
        back = [len(p.read_text(encoding="utf-8")) for p in out.glob("r*/ask/*.reply.json")]
        good = sum(r["verdict"] == "pass" for r in rows)
        sent, models = [len(_rules(q)) + len(_text(q)) for q in asks], {}
        for q in asks:
            key = f"{q.get('model')} {(q.get('output_config') or {}).get('effort', '')}".strip()
            models[key] = models.get(key, 0) + 1
        print(f"\n{out}  [{about['set'] or 'no switches'}]  right {good} of {len(rows)}"
              + ("" if not any(_alive(d.parent) for d in out.glob("r*/pid")) else "  (STILL RUNNING)"))
        print(f"  Claude was asked {len(asks)} times {models}; {sum(sent) // max(1, len(sent))} characters each, "
              f"{sum(back) // max(1, len(back))} back")
        for r in rows:
            if r["verdict"] != "pass":
                print(f"  wrong {r['id']} #{r['turn']} \"{r['say'][:70]}\" -> {r['why'][:160]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    s = sub.add_parser("start")
    s.add_argument("scenes", type=Path)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--set", default="", help="switches of jarvis/control_brain.py: name=value, with commas")
    s.add_argument("--readers", type=int, default=1)
    s.add_argument("--tree", type=Path, help="another copy of the code")
    s.add_argument("--only", default="", help="ids to play, with commas")
    n = sub.add_parser("next")
    n.add_argument("dir", type=Path)
    n.add_argument("reply", nargs="?", choices=["-"])
    r = sub.add_parser("result")
    r.add_argument("dirs", type=Path, nargs="+")
    a = ap.parse_args(argv)
    return {"start": start, "next": next_, "result": result}[a.do](a)


if __name__ == "__main__":
    raise SystemExit(main())
