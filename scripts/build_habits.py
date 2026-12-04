"""Build data/habits.json from his own history and replay every command through the
habit lane (jarvis.habits; design note: "finding what the common things I do are
... zero cost for the most common ones").

Reads data/command_log.jsonl, the Telegram lines in data/jarvis.log*, data/confirmed.jsonl.
Writes data/habits.json (the app also rebuilds it at start-up, on a low-priority thread).

  .venv\\Scripts\\python scripts\\build_habits.py              build, write, summary
  .venv\\Scripts\\python scripts\\build_habits.py --dry        build and show, write nothing
  .venv\\Scripts\\python scripts\\build_habits.py --replay     + every command through the lane
                                                             (prequential and in sample)
  .venv\\Scripts\\python scripts\\build_habits.py --replay --fast
                                                             + the fast lane's share (approx.)
  --data DIR / --out FILE / --min-uses N / --show N
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import confirm, habits  # noqa: E402


def _cfg(min_uses: int | None) -> dict:
    try:
        from jarvis.config import load_config
        cfg = dict(load_config().get("habits") or {})
    except Exception:
        cfg = {}
    if min_uses is not None:
        cfg["min_uses"] = min_uses
    return cfg


def _show_table(data: dict, cfg: dict, n: int) -> None:
    tab = habits.Table(data, cfg)
    print(f"built {data['built']} in {data.get('build_ms')} ms; counts {data['counts']}")
    print("left out:", ", ".join(f"{k} {v}" for k, v in list(data["skipped"].items())[:14]))
    print(f"\nqualifying (min_uses {tab.min_uses}, max_wrong_share {tab.max_wrong}): "
          f"{len(tab.phrases)} phrases, {len(tab.families)} families, {len(tab.songs)} songs")
    for title, store in (("phrases", tab.phrases), ("families", tab.families),
                         ("songs", tab.songs)):
        for k, h in sorted(store.items(), key=lambda kv: -kv[1].uses)[:n]:
            say = (data[title].get(k) or {}).get("say", k)
            print(f"  {title[:-1]:7} {say!r:42} -> {h.tool} {h.args}  ({h.uses} clean)")
    print("  window apps:", ", ".join(sorted(tab.apps.values())) or "none")
    print("  speakers:", ", ".join(sorted(tab.devices.values())) or "none")
    print("  open template apps:", ", ".join(sorted(tab.opens.values())) or "none")
    # Near misses: one clean use short, or held back by a contradiction.
    near = []
    for k, e in tab.raw_phrases.items():
        if k in tab.phrases:
            continue
        aid = max(e.acts, key=lambda a: (e.acts[a][0], -e.acts[a][1]))
        c, w, u = e.acts[aid]
        if c >= 1:
            why = "held: " + ("last use undone" if e.last == "wrong" else "contradicted") \
                if tab.blocks(e, aid) else f"{c} clean"
            near.append((c, data["phrases"][k]["say"], e.pairs[aid], why))
    near.sort(key=lambda x: -x[0])
    print(f"\nnot yet ({len(near)} phrases with a clean use):")
    for c, say, pair, why in near[:n]:
        print(f"  {say!r:42} -> {pair[0]} {pair[1]}  ({why})")


def _fast_share(rows: list[dict], tg: list[dict]) -> dict:
    """The fast lane's words on the same history, with a "Right now" line turned into an
    approximate snapshot (Telegram: no snapshot, so only the words)."""
    from jarvis import fastlane
    fastlane.enable({})
    out = Counter()
    hits = []
    for ch, rs in (("voice", rows), ("telegram", tg)):
        for r in rs:
            if not r.get("heard") or r.get("source") in ("wake", "owner", "rule", "fast") \
                    or r.get("answering") or not r.get("tool"):
                continue
            st = habits.state_from_context(r.get("context"))
            hit = fastlane.decide(r["heard"], r.get("heard_2") if ch == "voice" else None, st)
            if hit is None:
                continue
            args = r.get("args") if isinstance(r.get("args"), dict) else {}
            same = confirm.same_action(hit[0], hit[1], r["tool"], args)
            out[f"{ch} {'agree' if same else 'differ'}"] += 1
            hits.append((ch, r.get("t"), r["heard"], hit, r["tool"], args, same))
    fastlane.disable()
    return {"counts": dict(out), "rows": hits}


def _print_replay(name: str, rep: dict, show: int) -> None:
    print(f"\n== replay, {name} ==")
    print(f"commands {rep['rows']}; asked the lane {rep['asked']} (the rest: "
          + ", ".join(f"{k} {v}" for k, v in rep["skipped"].items()) + ")")
    print(f"decided locally {rep['decided']}: agree {rep['agree']}, DISAGREE "
          f"{rep['disagree']}")
    print("  by how:", rep["by_via"], " by tool:", rep["by_tool"])
    print("  what had been carried out:", rep["by_status"])
    for d in rep["disagreements"]:
        print(f"  DISAGREE {d['t']} {d['channel']} {d['heard']!r} / {d['heard_2']!r}: habit "
              f"{d['habit']} vs actual {d['actual']} ({d['actual_status']}, {d['outcome']})")
    for d in rep["decided_rows"][:show]:
        print(f"  {d['t']} {d['channel']:8} {d['heard']!r:40} -> {d['habit'][0]} "
              f"{d['habit'][1]} ({d['via']})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--out", default=None, help="the table file (default data/habits.json)")
    ap.add_argument("--dry", action="store_true", help="write nothing")
    ap.add_argument("--replay", action="store_true", help="replay every command")
    ap.add_argument("--fast", action="store_true", help="with --replay: the fast lane too")
    ap.add_argument("--min-uses", type=int, default=None)
    ap.add_argument("--show", type=int, default=25)
    ap.add_argument("--json", default=None, help="write the replay report to this file")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    logging.basicConfig(level=logging.WARNING)
    cfg = _cfg(a.min_uses)
    data_dir = Path(a.data)
    t0 = time.perf_counter()
    rows = habits.read_jsonl(data_dir / "command_log.jsonl")
    lines = habits.read_log_lines(data_dir)
    tg = habits.telegram_rows(lines)
    labels = habits.read_labels(data_dir / "confirmed.jsonl")
    data = habits.build(rows, tg, lines, labels, cfg=cfg)
    print(f"read {len(rows)} commands, {len(tg)} Telegram commands, {len(labels)} labels "
          f"in {(time.perf_counter() - t0) * 1000:.0f} ms total")
    _show_table(data, cfg, a.show)
    if not a.dry:
        out = Path(a.out) if a.out else data_dir / "habits.json"
        habits.write(data, out)
        print(f"\nwrote {out}")
    if a.replay:
        reports = {}
        for name, pre in (("prequential (only what was known before each command)", True),
                          ("in sample (the table from everything)", False)):
            t1 = time.perf_counter()
            rep = habits.replay(rows, tg, lines, labels, cfg, prequential=pre)
            rep["ms"] = round((time.perf_counter() - t1) * 1000)
            _print_replay(name, rep, a.show if not pre else 0)
            reports["prequential" if pre else "in_sample"] = rep
        # The lane's own speed on the real table.
        tab = habits.Table(data, cfg)
        texts = [r["heard"] for r in rows if r.get("heard")][:300]
        t1 = time.perf_counter()
        for x in texts:
            habits.decide_with(tab, x, None, None)
        per = (time.perf_counter() - t1) / max(1, len(texts)) * 1e6
        print(f"\ndecide: {per:.0f} microseconds a command on average ({len(texts)} commands)")
        reports["decide_us"] = round(per, 1)
        if a.fast:
            fs = _fast_share(rows, tg)
            print("\n== the fast lane on the same history (approximate snapshot) ==")
            print(fs["counts"])
            for ch, t, heard, hit, tool, args, same in fs["rows"]:
                if not same:
                    print(f"  differ {t} {ch} {heard!r}: fast {hit} vs actual {tool} {args}")
            reports["fast"] = fs["counts"]
        if a.json:
            Path(a.json).write_text(json.dumps(reports, ensure_ascii=False, indent=1,
                                               default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
