"""Measure the name dictionary (jarvis/vocab.py) on his own recordings.

- Phrase batch 1 (data/phrase_train/20261118-0257: 40 lines, true text, what Whisper
  and ElevenLabs heard in report.json): which dictionary names each hearing finds.
- His ordinary sentences (data/wake_train/neg_*.wav, heard here by local Whisper): none
  may gain a name.
- The Whisper second pass: the clip heard again with only the closest names as the
  prompt; words wrong before / after on the 40 lines, and whether talk gains names.

Starts its own whisper-server (large-v3) on a test port and stops it at the end. Stop
Jarvis first (the GPU). Hearings are cached in data/vocab_eval/hearings.json so a second
run doesn't redo them (--fresh redoes them). Free: no ElevenLabs calls.

  .venv\\Scripts\\python scripts\\eval_vocab.py [--limit 3] [--threshold 0.74]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import vocab  # noqa: E402
from jarvis.config import load_config  # noqa: E402

BATCH = ROOT / "data" / "phrase_train" / "20261118-0257"
NEG = ROOT / "data" / "wake_train"
CACHE = ROOT / "data" / "vocab_eval" / "hearings.json"
PORT = 8797


def read_wav(p: Path) -> np.ndarray:
    with wave.open(str(p), "rb") as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        a = np.frombuffer(w.readframes(n), np.int16).astype(np.float32) / 32768
    if ch > 1:
        a = a.reshape(-1, ch).mean(1)
    if sr != 16000:
        idx = np.linspace(0, len(a) - 1, int(len(a) * 16000 / sr))
        a = np.interp(idx, np.arange(len(a)), a).astype(np.float32)
    return a


def wav_bytes(a: np.ndarray) -> bytes:
    import io
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


class Server:
    def __init__(self, cfg: dict):
        wc = cfg["stt"]["whisper"]
        exe = ROOT / wc["exe"]
        model = ROOT / wc["large_model"]
        self.url = f"http://127.0.0.1:{PORT}"
        self.proc = subprocess.Popen(
            [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(PORT),
             "-l", "en", "-nt", "-t", "4"], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 60:
            try:
                self.hear(np.zeros(8000, np.float32))
                return
            except requests.RequestException:
                time.sleep(0.5)
        raise RuntimeError("whisper-server didn't start")

    def hear(self, a: np.ndarray, prompt: str = "") -> str:
        data = {"response_format": "json", "temperature": "0.0"}
        if prompt:
            data["prompt"] = prompt
        r = requests.post(self.url + "/inference",
                          files={"file": ("a.wav", wav_bytes(a), "audio/wav")},
                          data=data, timeout=30)
        r.raise_for_status()
        return str(r.json().get("text", "")).strip()

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def norm_words(t: str) -> list[str]:
    t = t.lower().replace("-", " ")
    t = re.sub(r"\bhey,? jarvis\b", " ", t)
    return re.findall(r"[a-z0-9']+", t)


def wer(ref: str, hyp: str) -> tuple[int, int]:
    r, h = norm_words(ref), norm_words(hyp)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def known_names() -> list[str]:
    try:
        d = json.loads((ROOT / "data" / "memory.json").read_text(encoding="utf-8"))
        return [n["name"] for n in d.get("names", []) if isinstance(n, dict) and n.get("name")]
    except (OSError, ValueError):
        return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--threshold", type=float, default=vocab.MATCH)
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--no-whisper", action="store_true", help="matching only (cache)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    rep = json.loads((BATCH / "report.json").read_text(encoding="utf-8"))
    lines = rep["lines"][: a.limit or None]
    negs = sorted(n for n in NEG.glob("neg_*.wav") if n.stem[4:].isdigit())[: a.limit or None]
    names = known_names()
    ents = vocab.entries(None, names)
    print(f"dictionary: {len(ents)} entries ({len(names)} from memory)")
    cache = {} if a.fresh or not CACHE.exists() else json.loads(CACHE.read_text("utf-8"))
    srv = None
    try:
        need = [n.name for n in negs if f"neg:{n.name}" not in cache]
        if need and not a.no_whisper:
            srv = Server(load_config())
            for n in negs:
                k = f"neg:{n.name}"
                if k not in cache:
                    cache[k] = srv.hear(read_wav(n))
        # --- matching on the 40 lines and the negatives
        hit = miss = false = 0
        rows = []
        for ln in lines:
            truth = {m.entry.name for m in vocab.matches(ln["text"], ents, 0.95)}
            for src in ("whisper", "scribe_after"):
                heard = ln[src]["heard"]
                got = {m.entry.name: m for m in vocab.matches(heard, ents, a.threshold)}
                h = truth & set(got)
                f = set(got) - truth
                hit += len(h)
                miss += len(truth - set(got))
                false += len(f)
                if truth or f:
                    rows.append(f"  {ln['id']} {src[:7]:7} truth={sorted(truth)} "
                                f"found={[(k, got[k].heard, got[k].score) for k in got]}")
        print("\n".join(rows))
        print(f"lines: names found {hit}, missed {miss}, extra {false}")
        neg_false = []
        for n in negs:
            t = cache.get(f"neg:{n.name}", "")
            for m in [x for x in vocab.candidates([t], names, threshold=a.threshold)]:
                neg_false.append((n.name, t, m.entry.name, m.heard, m.score))
        print(f"ordinary sentences: {len(negs)}, gained a name: {len(neg_false)}")
        for x in neg_false:
            print("   ", x)
        # --- Whisper second pass with the closest names as the prompt
        if not a.no_whisper:
            if srv is None:
                srv = Server(load_config())
            before = after = total = rw = both = 0
            changed = []
            for ln in lines:
                clip = BATCH / f"{ln['n']:02d}.wav"
                k1 = f"line:{clip.name}"
                if k1 not in cache:
                    cache[k1] = srv.hear(read_wav(clip))
                first = cache[k1]
                found = vocab.candidates([first], names, threshold=a.threshold)
                prompt = vocab.whisper_prompt(found)
                second = first
                if prompt:
                    k2 = f"line2:{clip.name}:{prompt}"
                    if k2 not in cache:
                        t0 = time.monotonic()
                        cache[k2] = srv.hear(read_wav(clip), prompt)
                        cache[k2 + ":ms"] = round((time.monotonic() - t0) * 1000)
                    second = cache[k2] if vocab.better_second(first, cache[k2], prompt,
                                                              ents) else first
                w1, n1 = wer(ln["text"], first)
                w2, _ = wer(ln["text"], second)
                fixed, _ch = vocab.rewrite(first, ents, a.threshold)
                rw += wer(ln["text"], fixed)[0]
                both += wer(ln["text"], vocab.rewrite(second, ents, a.threshold)[0])[0]
                if _ch:
                    changed.append(f"  {ln['id']} rewrite {first!r} -> {fixed!r}")
                before += w1
                after += w2
                total += n1
                if prompt:
                    changed.append(f"  {ln['id']} [{prompt}] {first!r} -> {second!r} "
                                   f"({w1} -> {w2} wrong, {cache.get(k2 + ':ms')} ms)")
            print("\n".join(changed))
            print(f"whisper words wrong on {len(lines)} lines: {before}/{total} "
                  f"({100 * before / max(1, total):.1f}%) -> {after}/{total} "
                  f"({100 * after / max(1, total):.1f}%)")
            print(f"whisper words wrong after the dictionary rewrite: {rw}/{total} "
                  f"({100 * rw / max(1, total):.1f}%); second pass + rewrite (as Jarvis "
                  f"runs them): {both}/{total} ({100 * both / max(1, total):.1f}%)")
            ngain = 0
            for n in negs:
                t = cache.get(f"neg:{n.name}", "")
                found = vocab.candidates([t], names, threshold=a.threshold)
                if found:
                    ngain += 1
            print(f"ordinary sentences that would get a second pass: {ngain}")
    finally:
        if srv is not None:
            srv.stop()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
