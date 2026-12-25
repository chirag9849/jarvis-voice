"""Where the time of his commands goes and whether they worked, from data/timing.jsonl
(jarvis.timing). Reads only; prints numbers, route and tool names, never words.

    .venv\\Scripts\\python scripts\\speed_report.py                    # every record
    .venv\\Scripts\\python scripts\\speed_report.py --days 7 --route claude
    .venv\\Scripts\\python scripts\\speed_report.py --file data\\replay.jsonl
    .venv\\Scripts\\python scripts\\speed_report.py --tools              # results per tool

Live use, the replay and the guided mic test are never mixed. Each gets, per route (local /
claude / screen / backup) and per path (before / after): the stages in ms (n, median, 75th,
90th, worst) and beside them the accuracy table. "unchecked" means nobody looked whether it
worked: it is never counted as a success. A before / after claim needs 15 pairs.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ("live", "guided", "replay")
ROUTES = ("local", "claude", "talk", "screen", "backup", "none")     # talk: control mode's conversation
PATHS = ("before", "after")
MIN_PAIRS = 15
FIRST, DONE = "LAST WORD TO FIRST ACTION", "LAST WORD TO ACTION DONE"
# (name, from mark, to mark).
STAGES = (
    (FIRST, "last_word", "effect"),
    (DONE, "last_word", "done"),
    ("wake to box drawn", "wake", "box"),
    ("wake to speech heard", "wake", "speech"),
    ("speech to first live text", "speech", "partial"),
    ("speech to first Scribe text", "speech", "scribe_partial"),
    ("last word to silence declared", "last_word", "end"),
    ("last word to right words, local", "last_word", "words_local"),
    ("last word to right words, Scribe", "last_word", "words_scribe"),
    ("Scribe right words to its final text", "words_scribe", "scribe"),
    ("last word to right choice, local", "last_word", "choice_local"),
    ("last word to right choice, Scribe", "last_word", "choice_scribe"),
    ("silence to local text", "end", "local"),
    ("silence to Scribe text", "end", "scribe"),
    ("silence to text settled", "end", "heard"),
    ("local lanes said no after", "lanes", "lanes_done"),
    ("text settled to Claude asked", "heard", "asked"),
    ("Claude to first token", "asked", "token"),
    ("Claude to first whole tool call", "asked", "tool"),
    ("Claude tool call whole to reply complete", "tool", "answered"),
    ("Claude in all", "asked", "answered"),
    ("text settled to usable decision", "heard", "usable"),
    ("usable decision to action starts", "usable", "dispatch"),
    ("action starts to first effect", "dispatch", "effect"),
    ("action itself", "dispatch", "done"),
    ("box stays after it", "done", "closed"),
    ("'stop' to over", "stop", "end_all"),
)
SIGNED = {n for n, a, b in STAGES if "right" in n}   # may be before the last word: negative
STEP_STAGES = (
    ("screen turn: sent to first token", "asked", "token"),
    ("screen turn: Claude in all", "asked", "answered"),
    ("screen turn: answer to first action", "answered", "dispatch"),
    ("screen turn: its actions", "dispatch", "done"),
    ("screen turn: wait for the screen", "done", "settled"),
    ("screen turn: new picture", "settled", "looked"),
)
RESULTS = ("yes", "no", "unchecked", "stopped", "replaced", "ignored", "asked", "answered")
JUDGED = ("right", "wrong", "false act", "missed")


def load(path: Path, days: float | None = None) -> list[dict]:
    rows, since = [], None
    if days:
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - days * 86400))
    for line in path.read_text("utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue                              # a line cut short by a power loss
        if isinstance(r, dict) and isinstance(r.get("ms"), dict) and \
                (since is None or str(r.get("t", "")) >= since):
            rows.append(r)
    return rows


def route(r: dict) -> str:
    if r.get("steps"):
        return "screen"
    lane = str(r.get("lane"))
    return lane if lane in ("claude", "talk", "backup", "none") else "local"


def spans(rows: list[dict]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        m = r["ms"]
        for name, a, b in STAGES:
            if a in m and b in m and (m[b] >= m[a] or name in SIGNED):
                out[name].append(m[b] - m[a])
        if "context_wait" in r:
            out["waited for the open tabs"].append(r["context_wait"])
        for s in r.get("steps") or []:
            for name, a, b in STEP_STAGES:
                if a in s and b in s and s[b] >= s[a]:
                    out[name].append(s[b] - s[a])
    return out


def pct(values: list[int], p: float) -> int:
    v = sorted(values)
    return v[max(0, math.ceil(len(v) * p / 100) - 1)]


def order(d: dict) -> list[str]:
    names = [s[0] for s in STAGES]
    names.insert(names.index("text settled to Claude asked"), "waited for the open tabs")
    return [n for n in names + [s[0] for s in STEP_STAGES] if n in d]


def stages(rows: list[dict]) -> list[str]:
    d = spans(rows)
    out = [f"  {'stage, ms':38}{'n':>5}{'median':>8}{'75th':>8}{'90th':>8}{'worst':>8}"]
    for n in order(d):
        v = d[n]
        out.append(f"  {n:38}{len(v):>5}{pct(v, 50):>8}{pct(v, 75):>8}{pct(v, 90):>8}"
                   f"{max(v):>8}")
    if any("done" in r["ms"] for r in rows):
        out.append(f"  actions with no first-effect stamp: "
                   f"{sum('done' in r['ms'] and 'effect' not in r['ms'] for r in rows)}")
    return out


def accuracy(groups: list[tuple[str, list[dict]]], judged: bool = False) -> list[str]:
    """One line per group: how the commands ended; judged (replay, guided test): whether
    it was the right action."""
    cols = JUDGED if judged else RESULTS
    key = "judge" if judged else "result"
    out = [f"  {'judged' if judged else 'result':22}{'n':>5}" +
           "".join(f"{c:>11}" for c in cols) + f"{'verified':>11}"]
    for name, rows in groups:
        rows = [r for r in rows if r.get(key)]
        if not rows:
            continue
        c = Counter(str(r[key]) for r in rows)
        ran = sum(r.get("result") in ("yes", "no", "unchecked") for r in rows)
        yes = sum(r.get("result") == "yes" for r in rows)
        out.append(f"  {name:22}{len(rows):>5}" + "".join(f"{c.get(k, 0):>11}" for k in cols) +
                   f"{f'{yes} of {ran}':>11}")
    return out if len(out) > 1 else []


def pairs(rows: list[dict], metric: str) -> list[int]:
    """after minus before for each line that ran both ways."""
    a, b = next((x, y) for n, x, y in STAGES if n == metric)
    got: dict = defaultdict(dict)
    for r in rows:
        if r.get("pair") is not None and a in r["ms"] and b in r["ms"]:
            got[r["pair"]][r.get("path")] = r["ms"][b] - r["ms"][a]
    return [v["after"] - v["before"] for v in got.values() if len(v) == 2]


def paired(rows: list[dict]) -> list[str]:
    out = []
    for metric in (FIRST, DONE):
        d = pairs(rows, metric)
        if not d:
            continue
        if len(d) < MIN_PAIRS:
            out.append(f"  {metric}, after minus before: too few pairs ({len(d)}, "
                       f"{MIN_PAIRS} needed)")
        else:
            out.append(f"  {metric}, after minus before, {len(d)} pairs: median "
                       f"{pct(d, 50):+d}, from {min(d):+d} to {max(d):+d}")
    return out


def notes(rows: list[dict]) -> list[str]:
    tries = Counter()
    for r in rows:
        tries.update(r.get("retries") or {})
    out = ["  extra model calls: " + (", ".join(f"{k} {n}" for k, n in tries.most_common())
                                      or "none")]
    for e in ("local", "scribe"):
        got = [r["misread_" + e] for r in rows if "misread_" + e in r]
        if got:
            out.append(f"  {e} live text led the local lanes to another choice first: "
                       f"{sum(n > 0 for n in got)} of {len(got)} commands")
    wasted = sum(1 for r in rows if "asked" in r["ms"] and "dispatch" not in r["ms"])
    out.append(f"  Claude asked, then nothing ran: {wasted}")
    dropped = sum(r.get("thrown", 0) for r in rows)
    if dropped:
        out.append(f"  early Claude answers thrown away: {dropped}")
    out.append(f"  started over by a second Hey Jarvis: {sum(bool(r.get('again')) for r in rows)}")
    return out


def report(rows: list[dict], tools: bool = False) -> str:
    lines: list[str] = []
    for source in SOURCES:
        mine = [r for r in rows if r.get("source", "live") == source]
        if not mine:
            continue
        lines += [f"=== {source.upper()}: {len(mine)} commands", ""]
        groups = []
        for name in ROUTES:
            for path in PATHS:
                got = [r for r in mine if route(r) == name and r.get("path") == path]
                if got:
                    groups.append((f"{name}, {path}", got))
        for title, got in groups:
            lines += [f"{title}: {len(got)} commands", *stages(got), ""]
        lines += accuracy(groups)
        lines += accuracy(groups, judged=True)
        lines += paired(mine) + notes(mine) + [""]
        if tools:
            by = defaultdict(list)
            for r in mine:
                by[str(r.get("tool"))].append(r)
            lines += accuracy(sorted(by.items(), key=lambda kv: -len(kv[1]))) + [""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", type=Path, default=ROOT / "data" / "timing.jsonl")
    ap.add_argument("--days", type=float)
    ap.add_argument("--route", choices=ROUTES)
    ap.add_argument("--tools", action="store_true")
    cli = ap.parse_args(argv)
    if not cli.file.exists():
        print(f"No records yet: {cli.file} is made by the first command after a restart.")
        return 1
    rows = load(cli.file, cli.days)
    if cli.route:
        rows = [r for r in rows if route(r) == cli.route]
    if not rows:
        print("No records match.")
        return 1
    print(report(rows, cli.tools))
    return 0


if __name__ == "__main__":
    sys.exit(main())
