"""Training sets from his confirmed commands (jarvis.learnlocal), for later fine-tunes.

  whisper_manifest.jsonl  one line per clip: {"id", "audio", "text", "source", "split"}
                          source "voice_log" (confirmed commands whose words two hearings
                          agree on) and "phrase_train" (the phrase recorder's clips, if
                          data/phrase_train/ has *.jsonl lines with "text" and "audio")
  qwen_chat.jsonl         {"id", "category", "split", "messages": [system, user, assistant]}
                          the local model's own prompt and the confirmed tool call

Reads data/ only; writes into --out (default data/training/). Nothing is trained here.

  .venv\\Scripts\\python scripts\\export_training.py [--out DIR] [--data DIR] [--no-system]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import learnlocal  # noqa: E402


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--out", default=None, help="folder for the files (default data/training)")
    ap.add_argument("--no-system", action="store_true",
                    help="leave the (long) system prompt out of each chat example")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    data = Path(a.data)
    out = Path(a.out) if a.out else data / "training"
    lane = learnlocal.LocalLane(data)
    lane.refresh(write=False)
    whisper = learnlocal.export_whisper(lane.items, data)
    phrases = learnlocal.import_phrases(data / "phrase_train")
    have = {r["id"] for r in whisper}
    whisper += [p for p in phrases if p["id"] not in have]
    system = None
    if not a.no_system:
        try:
            from jarvis.config import load_config
            system = learnlocal.local_system_prompt(load_config()["llm"])
        except Exception:
            system = learnlocal.local_system_prompt({})
    qwen = learnlocal.export_qwen(lane.items, system)
    _write(out / "whisper_manifest.jsonl", whisper)
    _write(out / "qwen_chat.jsonl", qwen)
    (out / "README.txt").write_text(
        f"Made {time.strftime('%Y-%m-%d %H:%M')} by scripts/export_training.py from "
        f"{data}.\nwhisper_manifest.jsonl: {len(whisper)} clips "
        f"({sum(1 for r in whisper if r['source'] == 'voice_log')} from the voice log, "
        f"{sum(1 for r in whisper if r['source'] == 'phrase_train')} recorded phrases).\n"
        f"qwen_chat.jsonl: {len(qwen)} confirmed decisions.\n", encoding="utf-8")
    print(f"whisper: {len(whisper)} clips; qwen: {len(qwen)} examples -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
