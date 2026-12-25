"""A "Hey Jarvis" detector trained on the owner's own voice.

The stock LiveKit model was trained mostly on synthetic American voices and catches
about half of the owner's "Hey Jarvis" on the webcam mic (2026-11-17). This adds a
small classifier on openWakeWord's speech features (melspectrogram -> 96-dim
embedding every 80 ms; both models ship with the openwakeword package, nothing to
download), trained on the owner's recordings. It runs next to LiveKit: either one
can wake Jarvis.

    train(positive_clips, negative_audio) -> saves data/wake_personal.npz
    PersonalWake().score(chunk)           -> 0..1 per 80 ms chunk, live

Training windows are 2 s of audio (16 embedding frames), positives aligned so the
phrase ends at the end of the window, as the live stream sees it at that moment.
"""
from __future__ import annotations

import logging
import os
import sys
import time
import types
from collections import deque
from pathlib import Path

import numpy as np

from .config import DATA_DIR

log = logging.getLogger("jarvis")
RATE = 16000
WIN = 2 * RATE              # 2 s of audio -> 16 embedding frames
FRAMES = 16
MODEL_FILE = DATA_DIR / "wake_personal.npz"

_features = None


def audio_features():
    """openwakeword's AudioFeatures, without the rest of that package: its __init__ imports a
    trainer Jarvis never uses, and with it sklearn and pandas (2.5 to 8 s of every start and
    100 MB, 2026-12-25). Training here imports sklearn itself when it runs."""
    trainer = "openwakeword.custom_verifier_model"
    stub = None
    if "openwakeword" not in sys.modules and trainer not in sys.modules:
        stub = sys.modules[trainer] = types.ModuleType(trainer)
        stub.train_custom_verifier = None
    try:
        from openwakeword.utils import AudioFeatures
    finally:
        if stub is not None:
            sys.modules.pop(trainer, None)
    return AudioFeatures


def _feat():
    global _features
    if _features is None:
        AudioFeatures = audio_features()
        _features = AudioFeatures(inference_framework="onnx")
    return _features


def _i16(a: np.ndarray) -> np.ndarray:
    return (np.clip(a, -1, 1) * 32767).astype(np.int16)


def embed(windows: np.ndarray) -> np.ndarray:
    """(N, 32000) float audio -> (N, 16*96) features."""
    if len(windows) == 0:
        return np.zeros((0, FRAMES * 96), np.float32)
    e = _feat().embed_clips(_i16(windows), batch_size=64)
    return e[:, -FRAMES:, :].reshape(len(windows), -1).astype(np.float32)


# ---- cutting clips into training windows -------------------------------------

def speech_end(clip: np.ndarray) -> int:
    """Sample where speech ends: the last 20 ms frame above 10% of the loudest."""
    hop = 320
    n = len(clip) // hop
    if n == 0:
        return len(clip)
    rms = np.sqrt(np.mean(clip[: n * hop].reshape(n, hop) ** 2, axis=1))
    loud = np.nonzero(rms >= 0.1 * rms.max())[0]
    return int((loud[-1] + 1) * hop) if len(loud) else len(clip)


def _window_ending_at(audio: np.ndarray, end: int, rng, floor: np.ndarray) -> np.ndarray:
    """2 s of audio ending at sample `end`, padded in front with background."""
    start = end - WIN
    if start >= 0:
        w = audio[start:end]
    else:
        pad = rng.choice(floor, -start) if len(floor) else np.zeros(-start, np.float32)
        w = np.concatenate([pad.astype(np.float32), audio[:end]])
    if len(w) < WIN:
        w = np.concatenate([w, np.zeros(WIN - len(w), np.float32)])
    return w


def _quiet_part(clip: np.ndarray) -> np.ndarray:
    """The clip's own background (first 0.2 s), to pad windows realistically."""
    q = clip[: int(0.2 * RATE)]
    return q if len(q) else np.zeros(1, np.float32)


def _augment(clip: np.ndarray, rng, noises: list[np.ndarray]) -> np.ndarray:
    """Louder/quieter, a little faster/slower, with some background speech or noise."""
    speed = rng.uniform(0.9, 1.1)
    idx = np.arange(0, len(clip) - 1, speed)
    out = np.interp(idx, np.arange(len(clip)), clip).astype(np.float32)
    out *= rng.uniform(0.4, 1.8)
    if noises and rng.random() < 0.6:
        n = noises[rng.integers(len(noises))]
        if len(n) > len(out):
            s = rng.integers(0, len(n) - len(out))
            seg = n[s:s + len(out)]
            snr_db = rng.uniform(5, 25)
            p_sig = np.mean(out ** 2) + 1e-9
            p_n = np.mean(seg ** 2) + 1e-9
            out = out + seg * np.sqrt(p_sig / (p_n * 10 ** (snr_db / 10)))
    return np.clip(out, -1, 1)


def positive_windows(clips: list[np.ndarray], rng, noises: list[np.ndarray],
                     per_clip: int = 20) -> tuple[np.ndarray, np.ndarray]:
    """(positives, hard negatives). Positives end just after the phrase ends (0-0.25 s
    later, like the live stream). Hard negatives end before it does, so the detector
    only fires on the whole phrase, not on "Hey Jar…"."""
    pos, hard = [], []
    for clip in clips:
        for k in range(per_clip):
            a = clip if k == 0 else _augment(clip, rng, noises)
            end = speech_end(a)
            floor = _quiet_part(a)
            j = int(rng.uniform(0.0, 0.25) * RATE)
            pos.append(_window_ending_at(np.concatenate([a, rng.choice(floor, j + 1)]),
                                         end + j, rng, floor))
            if k < 4:                                    # partial phrase
                cut = end - int(rng.uniform(0.35, 0.7) * RATE)
                if cut > RATE // 4:
                    hard.append(_window_ending_at(a, cut, rng, floor))
    return np.stack(pos), (np.stack(hard) if hard else np.zeros((0, WIN), np.float32))


def negative_windows(audio: list[np.ndarray], hop_s: float = 0.24,
                     limit: int = 6000) -> np.ndarray:
    """Every 2 s window (0.24 s apart) of speech that is not "Hey Jarvis"."""
    out = []
    hop = int(hop_s * RATE)
    for a in audio:
        if len(a) < WIN:
            a = np.concatenate([np.zeros(WIN - len(a), np.float32), a])
        for s in range(0, len(a) - WIN + 1, hop):
            out.append(a[s:s + WIN])
    if len(out) > limit:
        keep = np.random.default_rng(1).choice(len(out), limit, replace=False)
        out = [out[i] for i in keep]
    return np.stack(out) if out else np.zeros((0, WIN), np.float32)


# ---- training -----------------------------------------------------------------

def _fit(X: np.ndarray, y: np.ndarray):
    from sklearn.linear_model import LogisticRegression
    mean, std = X.mean(axis=0), X.std(axis=0) + 1e-6
    clf = LogisticRegression(C=0.05, class_weight="balanced", max_iter=3000)
    clf.fit((X - mean) / std, y)
    return clf.coef_[0].astype(np.float32), float(clf.intercept_[0]), mean, std


def _scores(X: np.ndarray, w, b, mean, std) -> np.ndarray:
    return 1 / (1 + np.exp(-(((X - mean) / std) @ w + b)))


# The kind of model fit() trains. "mlp": a small neural net (design note:
# "it's catching a lot of random things ... talking amongst each other"; the linear
# model scored his ordinary talk 0.9-1.0 too, the same switch that fixed "terminate").
KIND = "mlp"
HIDDEN, ALPHA = 32, 0.1


def _fit_mlp(X: np.ndarray, y: np.ndarray, seed: int = 0) -> dict:
    from sklearn.neural_network import MLPClassifier
    mean, std = X.mean(axis=0), X.std(axis=0) + 1e-6
    pos = y == 1
    rep = max(1, int((~pos).sum()) // max(1, int(pos.sum())))   # balance the classes
    Xb = np.concatenate([np.repeat(X[pos], rep, 0), X[~pos]])
    yb = np.concatenate([np.ones(int(pos.sum()) * rep), np.zeros(int((~pos).sum()))])
    clf = MLPClassifier(hidden_layer_sizes=(HIDDEN,), alpha=ALPHA, max_iter=300,
                        early_stopping=True, random_state=seed)
    clf.fit((Xb - mean) / std, yb)
    return {"W1": clf.coefs_[0].astype(np.float32),
            "b1": clf.intercepts_[0].astype(np.float32),
            "W2": clf.coefs_[1][:, 0].astype(np.float32),
            "b2": np.float32(clf.intercepts_[1][0]),
            "mean": mean.astype(np.float32), "std": std.astype(np.float32)}


def model_scores(m: dict, X: np.ndarray) -> np.ndarray:
    """Scores (0..1) for feature rows: the neural net, or the older linear model."""
    X = np.asarray(X, np.float32)
    if "W1" in m:
        h = np.maximum(0.0, ((X - m["mean"]) / m["std"]) @ m["W1"] + m["b1"])
        return 1.0 / (1.0 + np.exp(-(h @ m["W2"] + m["b2"])))
    return _scores(X, m["w"], float(m["b"]), m["mean"], m["std"])


def fit(positives: list[np.ndarray], negatives: list[np.ndarray],
        noises: list[np.ndarray] | None = None, seed: int = 0, per_clip: int = 20,
        neg_features: np.ndarray | None = None,
        pos_features: np.ndarray | None = None, kind: str | None = None) -> dict:
    """Train on the owner's "Hey Jarvis" clips vs other audio. Returns the weights.
    neg_features: the negatives already embedded (saves time across folds).
    pos_features: extra positives already embedded (wakes from real use)."""
    rng = np.random.default_rng(seed)
    noises = noises if noises is not None else negatives
    pos_w, hard_w = positive_windows(positives, rng, noises, per_clip=per_clip)
    Xp, Xh = embed(pos_w), embed(hard_w)
    if pos_features is not None and len(pos_features):
        Xp = np.concatenate([Xp, np.asarray(pos_features, np.float32)])
    Xn = neg_features if neg_features is not None else embed(negative_windows(negatives))
    X = np.concatenate([Xp, Xh, Xn])
    y = np.concatenate([np.ones(len(Xp)), np.zeros(len(Xh) + len(Xn))])
    if (kind or KIND) == "mlp":
        return _fit_mlp(X, y, seed)
    w, b, mean, std = _fit(X, y)
    return {"w": w, "b": np.float32(b), "mean": mean, "std": std}


def save(model: dict, threshold: float, path: Path = MODEL_FILE, **info) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **model, threshold=np.float32(threshold),
             when=time.strftime("%Y-%m-%d %H:%M"), **info)


def train(positives: list[np.ndarray], negatives: list[np.ndarray],
          noises: list[np.ndarray] | None = None, save: Path | None = MODEL_FILE,
          seed: int = 0) -> dict:
    """Train and save with a simple trigger level: just above the highest score any
    training negative got (used by tests; calibrate() picks a better one)."""
    t0 = time.monotonic()
    model = fit(positives, negatives, noises, seed)
    threshold = 0.9
    if save:
        globals()["save"](model, threshold, save, positives=len(positives))
    return {"threshold": threshold, "positive_clips": len(positives),
            "seconds": round(time.monotonic() - t0, 1)}


# ---- choosing the trigger level --------------------------------------------------

GATE = 0.02          # the stock model must react at least this much at the same moment
TS = (0.9, 0.95, 0.97, 0.98, 0.99, 0.995, 0.999)
GATES = (0.01, 0.02, 0.03)
# While the PC plays sound the stock model's score collapses under the video, so the
# gate there looks at its best reaction over the last LOOKBACK steps (~0.5 s) and may be
# lower (tested 2026-11-17 on the owner's clips mixed with other speech).
PLAY_GATES = (0.0, 0.005, 0.01, 0.02)
LOOKBACK = 6
MIX_SNR_DB = 5.0


def triggers(fired: np.ndarray, debounce: int = 25) -> int:
    """Separate wakes in a run of 80 ms steps (2 s apart, like the live listener)."""
    n, last = 0, -10 ** 9
    for i in np.nonzero(fired)[0]:
        if i - last > debounce:
            n += 1
        last = i
    return n


def events(times: np.ndarray, hit: np.ndarray, gap: float = 2.0) -> int:
    """Separate wakes among windows recorded at `times` (seconds)."""
    ts = np.sort(np.asarray(times, np.float64)[np.asarray(hit, bool)])
    return 0 if len(ts) == 0 else 1 + int(np.sum(np.diff(ts) > gap))


def recent_max(s: np.ndarray, n: int = LOOKBACK) -> np.ndarray:
    """Each step's best score over the last n steps."""
    src = np.asarray(s, np.float32)
    out = src.copy()
    for k in range(1, min(n, len(out))):
        out[k:] = np.maximum(out[k:], src[:-k])
    return out


def fires(p: np.ndarray, s: np.ndarray, T: float, gate: float, level: float,
          lookback: int = 1) -> np.ndarray:
    """The listener's rule per step: stock >= level, or personal >= T while stock
    (its best over the last `lookback` steps) >= gate."""
    s = np.asarray(s, np.float32)[: len(p)]
    p = np.asarray(p)[: len(s)]
    g = recent_max(s, lookback) if lookback > 1 else s
    return ((p >= T) & (g >= gate)) | (s >= level)


def mix(clip: np.ndarray, bg: np.ndarray, snr_db: float) -> np.ndarray:
    """clip with bg underneath at snr_db (like a video playing from the speakers)."""
    seg = bg[: len(clip)]
    if len(seg) < len(clip):
        seg = np.concatenate([seg, np.zeros(len(clip) - len(seg), np.float32)])
    p_sig = np.mean(clip ** 2) + 1e-9
    p_n = np.mean(seg ** 2) + 1e-9
    out = clip + seg * np.sqrt(p_sig / (p_n * 10 ** (snr_db / 10)))
    return np.clip(out, -1, 1).astype(np.float32)


def _stream(clips: list[np.ndarray]) -> np.ndarray:
    if not clips:
        return np.zeros(RATE, np.float32)
    return np.concatenate([np.concatenate([a, np.zeros(8000, np.float32)]) for a in clips])


def _fold_of(times: np.ndarray, folds: int) -> np.ndarray:
    """Live windows go to folds by the minute they were heard, so overlapping windows
    never end up on both sides of a test."""
    minute = np.floor(np.asarray(times, np.float64) / 60).astype(np.int64)
    return (minute * 7919) % folds


def calibrate(positives: list[np.ndarray], owner_talk: list[np.ndarray],
              others_train: list[np.ndarray], others_test: list[np.ndarray], stock,
              stock_threshold: float, live: dict | None = None, folds: int = 3,
              report=lambda s: None, save_to: Path | None = MODEL_FILE) -> dict:
    """Pick the personal trigger level and the stock gates from held-out data, then
    train on everything and save.

    Held out per fold: some of the owner's "Hey Jarvis" clips (also mixed with other
    speech, like a video playing), some of the owner's ordinary talk (2026-11-17: the
    personal model fired on the owner's own talk, which the first version never tested),
    an unseen stream of other people's speech, and the windows Jarvis collected in real
    use (jarvis.wakelearn). Picks the (trigger, gate) that catches the most while adding
    no false wakes on talk or other speech beyond what the stock model does alone.
    stock(audio) -> per-80 ms stock scores."""
    from .wakelearn import empty_live
    live = live if live is not None else empty_live()
    rng = np.random.default_rng(0)
    p_order = rng.permutation(len(positives))
    o_order = rng.permutation(len(owner_talk))
    others_stream = _stream(others_test)
    others_stock = stock(others_stream)
    neg_fold = _fold_of(live["neg_t"], folds)
    pos_fold = _fold_of(live["pos_t"], folds)
    runs = {"pos": [], "mix": [], "talk": [], "others": [], "live_neg": [], "live_pos": []}
    tmp = MODEL_FILE.with_name(f"wake_personal_fold_{os.getpid()}.npz")
    report("Preparing…")
    Xn_others = embed(negative_windows(others_train))
    for k in range(folds):
        hp = set(p_order[k::folds].tolist())
        ho = set(o_order[k::folds].tolist())
        talk_train = [c for i, c in enumerate(owner_talk) if i not in ho]
        report(f"Checking ({k + 1}/{folds})…")
        model = fit([c for i, c in enumerate(positives) if i not in hp], talk_train,
                    noises=talk_train + others_train, seed=k, per_clip=10,
                    neg_features=np.concatenate([
                        Xn_others, embed(negative_windows(talk_train)),
                        live["neg"][neg_fold != k].astype(np.float32)]),
                    pos_features=live["pos"][pos_fold != k])
        save(model, 0.5, tmp)
        m = PersonalWake(tmp)
        talk = _stream([owner_talk[i] for i in ho])
        runs["talk"].append((scan(talk, m), stock(talk)))
        runs["others"].append((scan(others_stream, m), others_stock))
        for i in sorted(hp):
            clip = positives[i]
            s = np.concatenate([clip[:3200], clip, np.zeros(RATE, np.float32)])
            lim = (3200 + speech_end(clip) + RATE) // 1280
            runs["pos"].append((scan(s, m)[:lim], stock(s)[:lim]))
            off = int(rng.integers(0, max(1, len(others_stream) - len(s))))
            mixed = mix(s, others_stream[off:], MIX_SNR_DB)
            runs["mix"].append((scan(mixed, m)[:lim], stock(mixed)[:lim]))
        for side, sel in (("neg", neg_fold == k), ("pos", pos_fold == k)):
            X = live[side][sel].astype(np.float32)
            p = model_scores(model, X) if len(X) else np.zeros(0, np.float32)
            runs["live_" + side].append((p, live[side + "_stock"][sel],
                                         live[side + "_s6"][sel], live[side + "_t"][sel]))
    tmp.unlink(missing_ok=True)

    level = stock_threshold
    stock_talk = sum(triggers(s >= level) for _, s in runs["talk"])
    stock_others = triggers(others_stock >= level)
    idle_h = float(live["idle_s"]) / 3600
    allowed_live = int(idle_h / folds / 2)        # held out: <= 1 per 2 hours of listening

    def check(T, gate, lookback):
        def live_hits(p, st, s6):
            return (p >= T) & ((s6 if lookback > 1 else st) >= gate)
        f_talk = sum(triggers(fires(p, s, T, gate, level, lookback)) for p, s in runs["talk"])
        f_oth = max((triggers(fires(p, s, T, gate, level, lookback))
                     for p, s in runs["others"]), default=0)
        f_live = sum(events(t, live_hits(p, st, s6)) for p, st, s6, t in runs["live_neg"])
        ok = f_talk <= stock_talk and f_oth <= stock_others and f_live <= allowed_live
        live_caught = sum(events(t, live_hits(p, st, s6), gap=1.0)
                          for p, st, s6, t in runs["live_pos"])
        return ok, f_talk, f_oth, f_live, live_caught

    best = None
    # Strictest first, so a tie keeps the stricter setting, the stock gate before the
    # trigger: the gate doesn't depend on the personal model, whose weak spot is the
    # owner's own talk (2026-11-17: all four live false wakes had stock exactly 0.02).
    for gate in reversed(GATES):
        for T in reversed(TS):
            ok, *_, live_caught = check(T, gate, 1)
            if not ok:
                continue
            caught = sum(bool(fires(p, s, T, gate, level).any()) for p, s in runs["pos"])
            if best is None or caught + live_caught > best[2]:
                best = (T, gate, caught + live_caught, caught)
    T, gate, _, caught = best if best else (TS[-1], GATES[-1], 0, 0)
    play_gate = gate
    mix_caught = sum(bool(fires(p, s, T, gate, level, LOOKBACK).any()) for p, s in runs["mix"])
    for g in reversed(PLAY_GATES):
        ok, *_ = check(T, g, LOOKBACK)
        c = sum(bool(fires(p, s, T, g, level, LOOKBACK).any()) for p, s in runs["mix"])
        if ok and c > mix_caught:
            play_gate, mix_caught = g, c
    _, f_talk, f_oth, f_live, live_caught = check(T, gate, 1)
    result = {
        "threshold": T, "gate": gate, "play_gate": play_gate,
        "caught": int(caught), "held_out": len(runs["pos"]),
        "stock_caught": int(sum(bool((s >= level).any()) for _, s in runs["pos"])),
        "caught_with_video": int(mix_caught),
        "stock_caught_with_video": int(sum(bool((s >= level).any()) for _, s in runs["mix"])),
        "false_wakes_talk": int(f_talk), "false_wakes_others": int(f_oth),
        "false_wakes_live": int(f_live), "false_wakes_stock": int(stock_others),
        "talk_min": round(sum(len(p) for p, _ in runs["talk"]) * 0.08 / 60, 1),
        "test_speech_min": round(len(others_stream) / RATE / 60, 1),
        "live_negatives": int(len(live["neg"])),
        "live_wakes": int(len(np.unique(np.round(live["pos_t"], 0)))),
        "live_caught": int(live_caught),
        "listening_hours": round(idle_h, 1),
    }
    if save_to is not None:
        report("Training on all your recordings…")
        Xn_all = np.concatenate([Xn_others, embed(negative_windows(others_test)),
                                 embed(negative_windows(owner_talk)),
                                 live["neg"].astype(np.float32)])
        save(fit(positives, owner_talk, noises=owner_talk + others_train, seed=99,
                 neg_features=Xn_all, pos_features=live["pos"]),
             T, save_to, gate=np.float32(gate), play_gate=np.float32(play_gate),
             positives=len(positives))
    return result


# ---- live use -----------------------------------------------------------------

class PersonalWake:
    """Scores the live mic, 80 ms at a time, with the owner's trained model."""

    def __init__(self, path: Path = MODEL_FILE):
        # "with": the file is closed once the values are read (an open handle locked the
        # model file on Windows, so a retrain couldn't replace it). d[k] reads into memory.
        with np.load(path) as d:
            keys = ("W1", "b1", "W2", "b2") if "W1" in d else ("w", "b")
            self.m = {k: d[k] for k in keys + ("mean", "std")}
            self.mean, self.std = self.m["mean"], self.m["std"]
            self.dim = len(self.mean)
            self.threshold = float(d["threshold"])
            # Stock-model gates picked by calibrate(); older model files have only one.
            self.gate = float(d["gate"]) if "gate" in d else GATE
            self.play_gate = float(d["play_gate"]) if "play_gate" in d else self.gate
        self.last: np.ndarray | None = None        # features of the last scored step
        AudioFeatures = audio_features()
        self.features = AudioFeatures(inference_framework="onnx")   # own streaming state
        # openWakeWord keeps 10 s of audio and copies all of it into a list every 80 ms to read
        # the last 0.11 s (1 ms and ~300 page faults a step). Keep 1 s: far more than a step
        # reads, so the features are the same; reset() only clears it (25 Dec 2026).
        self.features.raw_data_buffer = deque(self.features.raw_data_buffer, maxlen=RATE)
        self._stream_features()

    def _stream_features(self) -> None:
        """Work out only the 80 ms that are new (jarvis.wakestream): the same features for a
        third of the work, and openWakeWord's own session, with the ~30 MB it grew on its
        first batch, is let go. Kept as it was if the two ever disagree."""
        try:
            from .wakestream import FRAMES as TALL, HOP, MELS, StreamEmbedding
            whole = self.features.embedding_model_predict
            model = Path(sys.modules["openwakeword.utils"].__file__).parent / \
                "resources" / "models" / "embedding_model.onnx"
            fast = StreamEmbedding(model)
            mel = np.random.default_rng(0).normal(3, 2, (TALL + 3 * HOP, MELS)).astype(np.float32)
            for i in range(0, 4 * HOP, HOP):
                w = mel[None, i:i + TALL, :, None]
                if not np.allclose(fast(w), whole(w), rtol=0, atol=1e-3):    # values are ~10
                    raise ValueError("other features than openWakeWord's")
        except Exception as e:
            log.warning("personal wake word: working out every window whole (%s: %s)",
                        type(e).__name__, e)
            return
        self.features.embedding_model_predict = fast
        self.features.embedding_model = None

    @staticmethod
    def available(path: Path = MODEL_FILE) -> bool:
        return path.exists()

    def score(self, chunk: np.ndarray) -> float:
        self.features(_i16(chunk))
        f = self.features.get_features(FRAMES).reshape(1, -1)
        if f.shape[1] != self.dim:
            self.last = None
            return 0.0
        self.last = f[0]
        return float(model_scores(self.m, f)[0])

    def reset(self) -> None:
        self.features.reset()


def scan(audio: np.ndarray, model: "PersonalWake", chunk: int = 1280) -> np.ndarray:
    """Live-style scores over a whole recording (for testing)."""
    model.reset()
    return np.array([model.score(audio[i:i + chunk])
                     for i in range(0, len(audio) - chunk + 1, chunk)])
