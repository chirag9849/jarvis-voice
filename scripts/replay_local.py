"""Replay logged commands through the local model by hand (jarvis.learnlocal). Inside
Jarvis this runs by itself when he's away (jarvis.idlereplay, design note:
"Automatically when idle"); this script is for running it on purpose.

  .venv\\Scripts\\python scripts\\replay_local.py --dry          what would be replayed
  .venv\\Scripts\\python scripts\\replay_local.py [--limit 200]  load, replay, unload

The model is the backup brain's (config [llm] backup_model, laid out like the backup:
backup_gpu_layers, backup_kv_type, backup_args; else model_path), read now, so its answers
count for the same model as the replay inside Jarvis. Its own llama-server on --port
(default 8777, never the backup brain's 8775), started only if
the graphics card has the model's memory plus 1 GB free, stopped at the end whatever
happens. Don't run it while Jarvis's backup model may be loading (Claude down or
paused). Answers go to data/local_replay.jsonl (or --out), one line per command, written
as it goes; commands already replayed with the same model are skipped. Reads data/
otherwise; never touches the screen, sound or Jarvis itself.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import idlereplay, learnlocal  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--out", default=None, help="replay file (default data/local_replay.jsonl)")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--model", default=None, help="model file (default: the backup brain's)")
    ap.add_argument("--margin-mb", type=int, default=1024)
    ap.add_argument("--dry", action="store_true", help="list what would be replayed, load nothing")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    from jarvis.config import load_config

    def llm_cfg() -> dict:
        llm = dict(load_config()["llm"])
        if a.model:
            llm["backup_model"] = a.model
        return llm

    loader = idlereplay.OwnServerLoader(llm_cfg, port=a.port)
    model = loader.model_name()
    data = Path(a.data)
    out = Path(a.out) if a.out else data / learnlocal.REPLAY_FILE
    lane = learnlocal.LocalLane(data)
    lane.refresh(write=False)
    done = set(learnlocal.load_replays(out, model))
    todo = learnlocal.replay_candidates(lane.items, done)[:a.limit]
    print(f"{len(todo)} commands to replay through {model} ({len(done)} done before).")
    if a.dry or not todo:
        for i in todo[:5]:
            print(f"  {i.t}  {i.label:9} {i.heard[:60]!r} -> {i.category}")
        return 0
    need = loader.need_mb() + a.margin_mb
    free = idlereplay.free_gpu_mb()
    if free is None or free < need:
        print(f"Not loading it: {free} MB free on the graphics card, {need} needed.")
        return 2
    t0 = time.time()
    n = agree = 0
    try:
        loader.load()
        out.parent.mkdir(parents=True, exist_ok=True)
        for item in todo:
            rec = learnlocal.replay([item], loader.decide, model)[0]
            with open(out, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
            agree += bool(learnlocal.agrees(item, rec.get("local")))
    finally:
        loader.unload()                      # unloaded whatever happened
    print(f"Replayed {n} in {time.time() - t0:.0f} s, local agreed with Claude {agree} "
          f"times; the model is unloaded.")
    lane.refresh(write=False)
    print(lane.progress_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
