"""The owner's own "terminate" detector: stops what Jarvis is doing, fast.

Design note: "it needs some, I think, voice training for the word 'terminate'
because that's quite essential that it quickly catches my 'terminate' word and pauses
things." Jarvis already heard "terminate" through the speech recogniser's text while a
command runs (listener._busy_step); this is a faster second ear next to it.

A small classifier on openWakeWord's speech features, trained on his recordings
(`jarvis.stop_train`). Live, it reuses the features the personal "Hey Jarvis" model already
computes every 80 ms (PersonalWake.last), so it costs almost nothing and fires a fraction
of a second after the word. It only acts while a command runs (the app checks).

Not "terminate": his ordinary talk, his "Hey Jarvis" clips, look-alike sentences
("determine", "terminal"...), other people's speech, and the talk snippets Jarvis keeps
from real use (data/wake_live).

2026-11-17 21:47, first training on his 30 clips: a logistic model caught 3 of 7 held-out
clips with no false stop, so the 60% gate left it unused. The owner: "make sure it does
use it, and we'll improve it over time later." So now: a small neural net (32 hidden
units, much better apart: his "terminate" 0.96-0.999 vs his talk <= 0.77 on held-out
data), always kept, trigger level = the lowest with no trigger on anything of his and at
most one held-out clip of other people's speech, never below 0.9. Over time: every
"terminate" the speech recogniser hears during a command saves the features around it
(data/stop_live/), and the next training uses them as extra positives.
"""
from __future__ import annotations

import json
import logging
import tempfile
import time
from pathlib import Path

import numpy as np
import sherpa_onnx

from . import commands, wakeword
from .config import DATA_DIR, ROOT

log = logging.getLogger("jarvis")
MODEL_FILE = DATA_DIR / "stop_personal.npz"
OUT = DATA_DIR / "stop_train"
REPORT = OUT / "report.json"
LIVE_DIR = DATA_DIR / "stop_live"      # "terminate"s heard in real use (features only)
TS = (0.9, 0.93, 0.95, 0.96, 0.97, 0.98, 0.99, 0.995, 0.999)
FLOOR = 0.9
OTHERS_ALLOWED = 1     # held-out clips of other people's speech allowed over the level
HIDDEN, ALPHA = 32, 0.1
DEBOUNCE_S = 1.5


def _relu_mlp(F: np.ndarray, m: dict) -> np.ndarray:
    h = np.maximum(0.0, ((F - m["mean"]) / m["std"]) @ m["W1"] + m["b1"])
    return 1.0 / (1.0 + np.exp(-(h @ m["W2"] + m["b2"])))


def model_scores(m: dict, F: np.ndarray) -> np.ndarray:
    """Scores (0..1) for feature rows: the neural net, or an older linear model."""
    F = np.asarray(F, np.float32)
    if "W1" in m:
        return _relu_mlp(F, m)
    return wakeword._scores(F, m["w"], m["b"], m["mean"], m["std"])


class PersonalStop:
    """Scores the features of the personal wake model's last 80 ms step."""

    def __init__(self, path: Path = MODEL_FILE):
        with np.load(path) as d:
            self.m = {k: d[k] for k in d.files if k not in ("when",)}
        self.threshold = float(self.m.pop("threshold"))
        self.dim = len(self.m["mean"])

    @staticmethod
    def available(path: Path = MODEL_FILE) -> bool:
        return path.exists()

    def score(self, features) -> float:
        if features is None or len(features) != self.dim:
            return 0.0
        return float(model_scores(self.m, np.asarray(features, np.float32)[None])[0])


KWS_DIR = ROOT / "models" / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
KWS_PART = "{}-epoch-12-avg-2-chunk-16-left-64.int8.onnx"
# The model's own word pieces (its bpe.model); another stop word is split by the longest piece that fits.
KWS_PIECES = {"terminate": "\u2581 TER M IN ATE", "stop": "\u2581ST O P", "skip": "\u2581S K I P"}
ROUTINE_WORDS = ("stop", "skip")    # a routine's countdown takes these too (jarvis.apphooks)


def _pieces(word: str, known: list[str]) -> str:
    rest, out = "\u2581" + word.upper().replace(" ", "\u2581"), []
    while rest:
        out.append(max((p for p in known if rest.startswith(p)), key=len))
        rest = rest[len(out[-1]):]
    return " ".join(out)


class SpokenStop:
    """"terminate" heard in the sound itself by a keyword spotter of a few MB, next to his trained one. Without its
    files the streaming model's text does it, as before (`online`, then loaded at the first listen)."""

    def __init__(self, word: str, online, folder: Path | None = KWS_DIR):
        self.word, self.online, self.kws = word.lower(), online, None
        if folder is None:
            return                              # the recogniser's text, asked for
        try:
            parts = {k: folder / KWS_PART.format(k) for k in ("encoder", "decoder", "joiner")}
            if not all(f.is_file() for f in (*parts.values(), folder / "tokens.txt")):
                raise FileNotFoundError(f"{folder.name} is not there or not complete")    # else the process dies
            with open(folder / "tokens.txt", encoding="utf-8") as f:
                known = [line.split()[0] for line in f if line.strip()]
            lines = [f"{KWS_PIECES.get(w) or _pieces(w, known)} :2.0 #0.1 @{w.replace(' ', '_')}"
                     for w in dict.fromkeys((self.word, *ROUTINE_WORDS))]
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "keywords.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
                self.kws = sherpa_onnx.KeywordSpotter(
                    tokens=str(folder / "tokens.txt"), keywords_file=str(Path(tmp) / "keywords.txt"),
                    num_threads=1, **{k: str(f) for k, f in parts.items()})
        except Exception as e:
            log.warning("stop word: no keyword spotter (%s); the streaming model hears it", e)

    def stream(self):
        return (self.kws or self.online).create_stream()

    def heard(self, stream, x: np.ndarray, also: tuple = ()) -> bool:
        """Feed one block; is the stop word (or one of `also`) in it now?"""
        stream.accept_waveform(16000, x)
        if self.kws is None:
            while self.online.is_ready(stream):
                self.online.decode_stream(stream)
            text = self.online.get_result(stream)
            return commands.says_stop(text, self.word) or any(w in text.lower().split() for w in also)
        hit = False
        while self.kws.is_ready(stream):
            self.kws.decode_stream(stream)
            got = self.kws.get_result(stream).replace("_", " ")
            if got:
                self.kws.reset_stream(stream)
                hit = hit or got == self.word or got in also
        return hit


def _read(pattern_dir: Path, glob: str) -> list[np.ndarray]:
    from .testaudio import read_wav
    return [read_wav(f) for f in sorted(pattern_dir.glob(glob))]


def training_data() -> dict:
    """Everything on disk: his "terminate" clips, his look-alike sentences, his other
    recordings, and other people's speech."""
    from .wake_train import OUT as WAKE_OUT
    others = [a for d in sorted((ROOT / "models").glob("*/test_wavs"))
              for a in _read(d, "*.wav")]
    return {"pos": _read(OUT, "pos_*.wav"),
            "alike": _read(OUT, "neg_*.wav"),
            "talk": _read(WAKE_OUT, "neg_*.wav") + _read(DATA_DIR / "enroll", "cmd_*.wav"),
            "wake": _read(WAKE_OUT, "pos_*.wav") + _read(DATA_DIR / "enroll", "wake_*.wav"),
            "others": others}


def _live_talk() -> np.ndarray | None:
    try:
        from .wakelearn import load_live
        neg = load_live()["neg"]
        return neg if len(neg) else None
    except Exception:
        log.debug("no live talk windows", exc_info=True)
        return None


def _split(items, every: int = 4):
    """(train, held out): every 4th item is held out."""
    return ([a for i, a in enumerate(items) if i % every != every - 1],
            [a for i, a in enumerate(items) if i % every == every - 1])


# ---- learning from real use ------------------------------------------------------------

def save_live(frames: list[np.ndarray], folder: Path | None = None) -> None:
    """The speech recogniser heard "terminate" during a command: keep the features of
    the last ~1.6 s (every 80 ms) for the next training. Features only, never audio."""
    if not frames:
        return
    folder = folder or LIVE_DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
        np.save(folder / f"stop_{time.strftime('%Y%m%d_%H%M%S')}.npy",
                np.stack(frames).astype(np.float32))
    except Exception:
        log.debug("couldn't keep the stop word example", exc_info=True)


def live_positives(folder: Path | None = None) -> np.ndarray | None:
    """Feature rows from real "terminate"s: from each, the steps 0.1-0.6 s before the
    recogniser's text came (the word sits at the end of those windows)."""
    folder = folder or LIVE_DIR
    rows = []
    for f in sorted(folder.glob("stop_*.npy")) if folder.exists() else []:
        try:
            a = np.load(f)
            rows.append(a[-9:-1] if len(a) >= 9 else a)
        except Exception:
            continue
    return np.concatenate(rows) if rows else None


# ---- training -----------------------------------------------------------------------------

def clip_features(clips: list[np.ndarray]) -> list[np.ndarray]:
    """Live-style features (every 80 ms, the personal wake model's extractor) of each
    clip, with 0.6 s of quiet before and after."""
    dim = wakeword.FRAMES * 96
    dummy = {"w": np.zeros(dim, np.float32), "b": np.float32(0),
             "mean": np.zeros(dim, np.float32), "std": np.ones(dim, np.float32)}
    out = []
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "m.npz"
        wakeword.save(dummy, 0.5, path)
        ex = wakeword.PersonalWake(path)
        pad = np.zeros(int(0.6 * wakeword.RATE), np.float32)
        for c in clips:
            a = np.concatenate([pad, c, pad])
            ex.reset()
            rows = []
            for k in range(0, len(a) - 1280 + 1, 1280):
                ex.score(a[k:k + 1280])
                if ex.last is not None:
                    rows.append(ex.last)
            out.append(np.array(rows, np.float32) if rows else np.zeros((0, dim), np.float32))
    return out


def fit(pos_clips: list[np.ndarray], neg_clips: list[np.ndarray],
        extra_neg: np.ndarray | None = None, extra_pos: np.ndarray | None = None,
        seed: int = 0) -> dict:
    """The small neural net on the owner's clips (augmented, phrase-end aligned, with
    partial-word hard negatives) vs everything else."""
    from sklearn.neural_network import MLPClassifier
    rng = np.random.default_rng(seed)
    pw, hw = wakeword.positive_windows(pos_clips, rng, neg_clips, per_clip=20)
    Xp, Xh = wakeword.embed(pw), wakeword.embed(hw)
    if extra_pos is not None and len(extra_pos):
        Xp = np.concatenate([Xp, extra_pos])
    Xn = [Xh, wakeword.embed(wakeword.negative_windows(neg_clips))]
    if extra_neg is not None and len(extra_neg):
        Xn.append(extra_neg)
    Xn = np.concatenate(Xn)
    allx = np.concatenate([Xp, Xn])
    mean, std = allx.mean(0), allx.std(0) + 1e-6
    rep = max(1, len(Xn) // max(1, len(Xp)))              # balance the classes
    X = (np.concatenate([np.repeat(Xp, rep, 0), Xn]) - mean) / std
    y = np.concatenate([np.ones(len(Xp) * rep), np.zeros(len(Xn))])
    clf = MLPClassifier(hidden_layer_sizes=(HIDDEN,), alpha=ALPHA, max_iter=300,
                        early_stopping=True, random_state=seed)
    clf.fit(X, y)
    return {"W1": clf.coefs_[0].astype(np.float32), "b1": clf.intercepts_[0].astype(np.float32),
            "W2": clf.coefs_[1][:, 0].astype(np.float32),
            "b2": np.float32(clf.intercepts_[1][0]),
            "mean": mean.astype(np.float32), "std": std.astype(np.float32)}


def pick_threshold(pos_max: np.ndarray, own: list[np.ndarray], others_max: np.ndarray,
                   spot: np.ndarray | None = None) -> tuple[float, int]:
    """The lowest level (not below FLOOR) with no trigger on anything of his (`own`:
    score streams of his talk / "Hey Jarvis" / look-alikes; `spot`: his talk snippets)
    and at most OTHERS_ALLOWED clips of other people's speech over it. Returns (level,
    held-out "terminate" clips caught)."""
    spot = np.zeros(0) if spot is None else np.asarray(spot)
    for t in TS:
        if any((s >= t).any() for s in own) or (spot >= t).any():
            continue
        if int((others_max >= t).sum()) > OTHERS_ALLOWED:
            continue
        return t, int((pos_max >= t).sum())
    return TS[-1], int((pos_max >= TS[-1]).sum())


def train_and_report(report=lambda s: None) -> dict:
    t0 = time.monotonic()
    d = training_data()
    if len(d["pos"]) < 8:
        raise RuntimeError(f"only {len(d['pos'])} recordings of \"terminate\"")
    live = _live_talk()
    real = live_positives()
    own_kinds = ("alike", "talk", "wake")
    pos_tr, pos_ho = _split(d["pos"])
    tr = {k: _split(d[k])[0] for k in own_kinds + ("others",)}
    ho = {k: _split(d[k])[1] for k in own_kinds + ("others",)}
    live_tr = live_ho = None
    if live is not None:
        idx = np.random.default_rng(0).permutation(len(live))
        live_tr, live_ho = live[idx[: len(live) // 2]], live[idx[len(live) // 2:]]
    report("Training on your \"terminate\"…")
    m = fit(pos_tr, sum(tr.values(), []), extra_neg=live_tr, extra_pos=real)
    report("Testing it on recordings it hasn't heard…")
    score = lambda clips: [model_scores(m, f) if len(f) else np.zeros(1)  # noqa: E731
                           for f in clip_features(clips)]
    pos_max = np.array([s.max() for s in score(pos_ho)])
    own = [s for k in own_kinds for s in score(ho[k])]
    others_max = np.array([s.max() for s in score(ho["others"])])
    spot = model_scores(m, live_ho) if live_ho is not None else None
    threshold, caught = pick_threshold(pos_max, own, others_max, spot)
    report("Training the final one on everything…")
    negatives = sum((d[k] for k in own_kinds + ("others",)), [])
    final = fit(d["pos"], negatives, extra_neg=live, extra_pos=real)
    MODEL_FILE.parent.mkdir(parents=True, exist_ok=True)
    np.savez(MODEL_FILE, **final, threshold=np.float32(threshold),
             when=time.strftime("%Y-%m-%d %H:%M"))
    result = {"used": True, "threshold": threshold, "caught": caught,
              "held_out": len(pos_ho), "recordings": len(d["pos"]),
              "real_use_examples": 0 if real is None else len(real),
              "negative_recordings": len(negatives),
              "live_talk_windows": 0 if live is None else len(live),
              "seconds": round(time.monotonic() - t0), "when": time.strftime("%Y-%m-%d %H:%M")}
    OUT.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    log.info("terminate training: %s", result)
    return result
