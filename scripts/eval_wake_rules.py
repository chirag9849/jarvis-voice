"""Which wake rule catches the owner's "Hey Jarvis" without firing on ordinary talk?

Held-out test (3 folds) of the personal wake model plus the stock model, on:
  - the owner's own "Hey Jarvis" recordings (caught = good)
  - the owner's own ordinary speech (commands, sentences): false wakes from the owner
    talking, which the live log showed is the real problem (2026-11-17)
  - other people's speech (the speech models' sample clips)
  - the owner's "Hey Jarvis" with other speech playing underneath at several loudness
    ratios, like a video playing from the speakers

    .venv\\Scripts\\python scripts\\eval_wake_rules.py [--bg-train]

--bg-train trains the fold models with loud background speech mixed into the
positives (0-20 dB instead of 5-25 dB), to see if that helps while a video plays.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis import wakeword as ww  # noqa: E402
from jarvis.config import DATA_DIR, ROOT, load_config  # noqa: E402
from jarvis.testaudio import read_wav  # noqa: E402
from jarvis.wake_train import OUT, _stock_scorer  # noqa: E402

RATE = 16000


def clips(folder: Path, pattern: str) -> list[np.ndarray]:
    return [read_wav(f) for f in sorted(folder.glob(pattern))]


def stream(parts: list[np.ndarray]) -> np.ndarray:
    return np.concatenate([np.concatenate([a, np.zeros(4000, np.float32)]) for a in parts])


def mix(clip: np.ndarray, bg: np.ndarray, snr_db: float) -> np.ndarray:
    seg = bg[: len(clip)]
    p_sig = np.mean(clip ** 2) + 1e-9
    p_n = np.mean(seg ** 2) + 1e-9
    return np.clip(clip + seg * np.sqrt(p_sig / (p_n * 10 ** (snr_db / 10))), -1, 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bg-train", action="store_true")
    ap.add_argument("--cache", help="save / reuse the scores in this file (fast re-runs)")
    args = ap.parse_args()
    import pickle
    if args.cache and Path(args.cache).exists():
        res, level = pickle.loads(Path(args.cache).read_bytes())
        return report(res, level)
    cfg = load_config()
    stock, level = _stock_scorer(cfg)

    pos = clips(OUT, "pos_*.wav") + clips(DATA_DIR / "enroll", "wake_*.wav") + clips(
        DATA_DIR / "backup_nvidia_broadcast" / "enroll", "wake_*.wav")
    owner_neg = clips(OUT, "neg_*.wav") + clips(DATA_DIR / "enroll", "cmd_*.wav") + clips(
        DATA_DIR / "backup_nvidia_broadcast" / "enroll", "cmd_*.wav")
    others = [read_wav(f) for d in sorted((ROOT / "models").glob("*/test_wavs"))
              for f in sorted(d.glob("*.wav")) if not f.name.startswith("8k")]
    print(f"{len(pos)} wake clips, {len(owner_neg)} owner talk clips "
          f"({sum(map(len, owner_neg)) / RATE / 60:.1f} min), {len(others)} other clips")

    if args.bg_train:
        orig = ww._augment

        def loud(clip, rng, noises):
            out = orig(clip, rng, [])
            if noises and rng.random() < 0.7:
                n = noises[rng.integers(len(noises))]
                if len(n) > len(out):
                    s = rng.integers(0, len(n) - len(out))
                    out = mix(out, n[s:], rng.uniform(0, 20))
            return out
        ww._augment = loud

    rng = np.random.default_rng(0)
    folds = 3
    p_order = rng.permutation(len(pos))
    o_order = rng.permutation(len(owner_neg))
    oth_train, oth_test = others[::2], others[1::2]
    bg = stream(oth_test)                      # "video" speech for the mixed test
    res = {"pos": [], "own": [], "oth": [], "mix": {snr: [] for snr in (10, 5, 0)}}
    oth_stream = stream(oth_test)
    oth_stock = stock(oth_stream)
    tmp = ww.MODEL_FILE.with_name("wake_eval_fold.npz")
    for k in range(folds):
        hp = set(p_order[k::folds].tolist())
        ho = set(o_order[k::folds].tolist())
        train_neg = [c for i, c in enumerate(owner_neg) if i not in ho] + oth_train
        model = ww.fit([c for i, c in enumerate(pos) if i not in hp], train_neg,
                       seed=k, per_clip=10)
        ww.save(model, 0.5, tmp)
        live = ww.PersonalWake(tmp)
        own_stream = stream([owner_neg[i] for i in ho])
        res["own"].append((ww.scan(own_stream, live), stock(own_stream)))
        res["oth"].append((ww.scan(oth_stream, live), oth_stock))
        for i in hp:
            clip = pos[i]
            s = np.concatenate([clip[:3200], clip, np.zeros(RATE, np.float32)])
            lim = (3200 + ww.speech_end(clip) + RATE) // 1280
            res["pos"].append((ww.scan(s, live)[:lim], stock(s)[:lim]))
            for snr in res["mix"]:
                off = int(rng.integers(0, len(bg) - len(s)))
                m = mix(s, bg[off:], snr) if snr is not None else s
                res["mix"][snr].append((ww.scan(m, live)[:lim], stock(m)[:lim]))
        print(f"fold {k + 1}/{folds} done", flush=True)
    tmp.unlink(missing_ok=True)
    if args.cache:
        Path(args.cache).write_bytes(pickle.dumps((res, level)))
    report(res, level)


def report(res: dict, level: float) -> None:
    def fires(p, s, T, gate, hold):
        raw = s = s[: len(p)]
        if hold < 0:                       # stock's best in the last -hold steps
            s = np.array([s[max(0, i + hold + 1):i + 1].max() for i in range(len(s))])
            hold = 1
        hit = (p >= T) & (s >= gate)
        if hold > 1:
            run = np.convolve(hit.astype(int), np.ones(hold, int), "full")[: len(hit)]
            hit = run >= hold
        return hit | (raw >= level)

    own_min = sum(len(p) for p, _ in res["own"]) * 0.08 / 60
    oth_min = len(res["oth"][0][0]) * 0.08 / 60
    print(f"\nstock alone: caught {sum((s >= level).any() for _, s in res['pos'])}"
          f"/{len(res['pos'])}, false on owner talk "
          f"{sum(ww.triggers(s >= level) for _, s in res['own'])}"
          f" ({own_min:.1f} min), on others {ww.triggers(res['oth'][0][1] >= level)}"
          f" ({oth_min:.1f} min)")
    print("T      gate  hold | caught  mix10 mix5 mix0 | false: owner talk  others")
    for T in (0.9, 0.95, 0.98, 0.99):
        for gate in (0.0, 0.005, 0.01, 0.02, 0.03):
            for hold in (1, -6, -12):
                c = sum(fires(p, s, T, gate, hold).any() for p, s in res["pos"])
                mx = [sum(fires(p, s, T, gate, hold).any() for p, s in res["mix"][snr])
                      for snr in (10, 5, 0)]
                fo = sum(ww.triggers(fires(p, s, T, gate, hold)) for p, s in res["own"])
                fx = max(ww.triggers(fires(p, s, T, gate, hold)) for p, s in res["oth"])
                print(f"{T:<6} {gate:<5} {hold:<4} | {c:>3}/{len(res['pos'])} "
                      f"{mx[0]:>5} {mx[1]:>4} {mx[2]:>4} | {fo:>10} {fx:>8}")


if __name__ == "__main__":
    main()
