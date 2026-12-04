"""Replay the command log through jarvis.nearcmd, in time order, and count what it would
have changed. Free: no model, no network, nothing written.

    python scripts/eval_nearcmd.py [--log data/command_log.jsonl] [--since 2026-11-24]
                                   [--show] [--set key=value ...]

For every spoken command that no local lane decided (Claude decided it, or it was
ignored), the store is built ONLY from commands at least 90 s older, the two hearings go
through nearcmd.repair_with, and a repair is scored against what really happened:

  saved     Claude decided it and he kept it; the repaired words did the same thing
            before, so a local lane would have decided it: one Claude call less.
  first try it was ignored / failed / asked back and he said it again within 60 s; the
            repaired words are what the second try did: one repeat less.
  wrong     the repaired words did something else than what he kept.
  on nothing  it was ignored and he did not say it again (a false wake or talk): a repair
            here is the failure rule 27 forbids. Must be 0.
  unknown   nothing in the log says what he meant.

--show prints the words (his own data: run it on his PC, never paste the output).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if sys.platform != "win32":
    import unittest  # noqa: F401  (off Windows, jarvis/__init__ then fakes the Windows pieces)


def _loose(action: str) -> tuple:
    """An action id as (kind, what must match): the same request by another tool or with
    the target taken from the situation counts as the same."""
    tool, _, raw = action.partition(" ")
    try:
        a = json.loads(raw) if raw else {}
    except ValueError:
        a = {}
    if tool in ("window", "window_ctl"):
        return ("window", a.get("action") or a.get("op"), a.get("monitor"), a.get("app"))
    if tool == "media":
        return ("media", a.get("action"), a.get("app"))
    if tool == "open_app":
        return ("open_app", a.get("name"), a.get("monitor"))
    return (tool, json.dumps(a, sort_keys=True))


def same(a: str, b: str) -> bool:
    x, y = _loose(a), _loose(b)
    if x[0] != y[0] or len(x) != len(y):
        return False
    # A target missing on one side (the fast lane takes it from what is playing).
    return all(p == q or p is None or q is None for p, q in zip(x[1:], y[1:]))


def run(rows: list[dict], since: str = "", cfg: dict | None = None) -> dict:
    from jarvis import habits, nearcmd

    rows = sorted([r for r in rows if isinstance(r, dict) and r.get("t")],
                  key=lambda r: habits._ts(r["t"]))
    now = habits._ts(rows[-1]["t"]) + 3600
    ts = [habits._ts(r["t"]) for r in rows]
    voice = [i for i, r in enumerate(rows)
             if r.get("heard") and r.get("source") not in ("wake", "owner")]

    def clean(i: int) -> bool:
        r = rows[i]
        if not r.get("tool") or r["tool"] in ("ignore", "ask", "answer") or \
                not str(r.get("outcome", "")).startswith("done"):
            return False
        low = str(r.get("outcome", "")).lower()
        if any(w in low for w in ("couldn't", "didn't", "stopped", "can't", "click the box")):
            return False
        return habits._status(r, rows[i + 1:i + 30], None, {}, now) != "wrong"

    is_clean = {i: clean(i) for i in voice}
    out = Counter()
    shown = []
    st = nearcmd.Store(cfg)
    fed = 0                                   # rows[:fed] are in the store
    order = sorted(voice)
    for i in order:
        r = rows[i]
        # Feed the store with everything at least 90 s older (its label is settled).
        while fed < len(rows) and ts[fed] < ts[i] - 90:
            f = rows[fed]
            if fed in is_clean and not f.get("answering") and \
                    f.get("tool") not in nearcmd._NEVER_TOOLS and \
                    all(habits.safe_words(h) for h in (f.get("heard"), f.get("heard_2")) if h):
                if is_clean[fed]:
                    fa = f.get("args") if isinstance(f.get("args"), dict) else {}
                    st.add(f["heard"], nearcmd.action_id(f.get("tool"), fa), f.get("tool"), fa)
                elif str(f.get("outcome", "")).startswith("stopped") or f.get("replaced"):
                    st.drop(f["heard"])
            fed += 1
        if r.get("answering") or r.get("source") not in ("model", None):
            continue
        if since and r["t"] < since:
            continue
        out["commands no local lane decided"] += 1
        got, why = nearcmd.repair_with(st, r.get("heard"), r.get("heard_2"))
        if got is None:
            continue
        out["repaired"] += 1
        mine = nearcmd.action_id(r.get("tool"), r.get("args") if isinstance(r.get("args"), dict) else {})
        nxt = next((j for j in voice if j > i and not rows[j].get("answering")), None)
        retry = nxt is not None and ts[nxt] - ts[i] <= 60 and is_clean.get(nxt)
        if is_clean[i]:
            kind = "saved" if same(got.action, mine) else "wrong"
        elif retry:
            then = nearcmd.action_id(rows[nxt].get("tool"), rows[nxt].get("args")
                                     if isinstance(rows[nxt].get("args"), dict) else {})
            kind = "first try" if same(got.action, then) else "wrong"
        elif r.get("tool") in ("ignore", None):
            kind = "on nothing"
        else:
            kind = "unknown"
        out[kind] += 1
        shown.append((kind, r["t"], r.get("heard"), r.get("heard_2"), got.say, got.score,
                      r.get("tool"), str(r.get("outcome"))[:40]))
    out["phrases he says (end)"] = len(st)
    return {"counts": dict(out), "shown": shown}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "data" / "command_log.jsonl"))
    ap.add_argument("--since", default="")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--set", nargs="*", default=[])
    a = ap.parse_args()
    from jarvis import habits
    cfg = {}
    for kv in a.set:
        k, _, v = kv.partition("=")
        cfg[k] = float(v) if "." in v else int(v)
    res = run(habits.read_jsonl(Path(a.log)), a.since, cfg)
    for k, v in sorted(res["counts"].items()):
        print(f"{v:5d}  {k}")
    if a.show:
        for row in res["shown"]:
            print(*row, sep=" | ")


if __name__ == "__main__":
    main()
