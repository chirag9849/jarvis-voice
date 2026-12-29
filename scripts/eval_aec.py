"""How well does each echo canceller keep the owner's "Hey Jarvis" when a song or a video
plays LOUD on the PC? (design note: "for it to catch 'Hey Jarvis' when a song
or something is playing at a loud volume ... go back to how Zoom does it").

Offline, nothing live: his own "Hey Jarvis" clips (data/wake_train/pos_*.wav, read only)
over real music / video sound from the speech models' sample clips (a rap song, a pop
song, a street interview, F1 radio), through a simulated echo path, with the reference
arriving like the live loopback does (10 ms packets, LEAD ms ahead of its echo, jitter).
Each candidate pipeline cleans the mic in 80 ms blocks exactly as the listener would;
then the stock wake model and his trained one score the result.

    .venv\\Scripts\\python scripts\\eval_aec.py --smoke            # 2 clips, 1 level
    .venv\\Scripts\\python scripts\\eval_aec.py [--clips 50] [--jobs 6] [--out DIR]
    .venv\\Scripts\\python scripts\\eval_aec.py --stt [--levels 15,10,5,0]   # words heard

Echo levels are "SER": his voice vs the PC's sound at the mic, in dB (live 2026-11-18
the room check put the music up to ~18 dB over his voice: SER -18). Paths: "room"
(speaker -> room -> mic, linear) and "nonlin" (a speaker that compresses loud peaks and a
mic gain that drifts +-3 dB, like the webcam's own gain control). Outputs go to --out
(never under data/).

Pipelines: raw (no cancelling), aec3 (WebRTC AEC3, the 2026-11-17 canceller), aec3_aligned
(AEC3 fed the lined-up reference), kalman / kalman_nl (jarvis.aec.KalmanEcho at 512 / 256,
linear / + cubed reference), k1024 (what Jarvis runs: AlignedEcho.KALMAN, 1024 / 256),
k1024_lin, k1024_res2 (+ residual suppressor), "a|b" = the better of two per 80 ms block.
"""
from __future__ import annotations

import re
import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

R = 16000
BLOCK = 1280
WARM_S = 6.0
GAP_BEFORE, GAP_AFTER = 1.0, 2.6
LEVELS = (5, 0, -5, -10, -15, -20)
PIPES = ("raw", "aec3", "kalman_nl", "k1024", "k1024_lin", "k1024_res2")
DUALS = (("raw", "aec3"), ("raw", "k1024"), ("aec3", "k1024"))
BGS = {
    "song": ["sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/test_wavs/rap1.wav",
             "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/test_wavs/qiqiu1.wav"],
    "video": ["sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/test_wavs/noise1-en.wav",
              "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/test_wavs/f1_noise.wav"],
}
DEFAULT_OUT = Path(os.environ.get("TEMP", ".")) / "jarvis_eval_aec"


# ---- audio ------------------------------------------------------------------------


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()


_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


_ORD = {"1st": "first", "2nd": "second", "3rd": "third", "4th": "fourth", "5th": "fifth",
        "6th": "sixth", "7th": "seventh", "8th": "eighth", "9th": "ninth", "10th": "tenth"}


_SAME = [("wi fi", "wifi"), ("you tube", "youtube"), ("whats app", "whatsapp"),
         ("chat gpt", "chatgpt"), ("eleven labs", "elevenlabs"), ("carry minati",
         "carryminati"), ("mr beast", "mrbeast"), ("thinkschool", "think school"),
         ("okay", "ok"), ("theater", "theatre"), ("ten eighty p", "1080p"),
         ("sound slick", "soundslick")]


def _number(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + ("" if rest == 0 else " " + _number(rest))
    return str(n)


def norm_words(text: str) -> list[str]:
    """Lower case, Hindi letters in Roman ones, no punctuation, small numbers as words."""
    try:
        from jarvis.hinglish import romanize
        text = romanize(text or "")
    except Exception:
        text = text or ""
    t = text.lower().replace("&", " and ").replace("’", "'")
    t = re.sub(r"\b1\.5\s*x?\b|\b1 and a half\b", " one and a half ", t)
    t = t.replace("'", "")
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    out = []
    for w in t.split():
        if w in _ORD:
            out.append(_ORD[w])
        elif w.isdigit() and len(w) <= 3:
            out.extend(_number(int(w)).split())
        elif re.fullmatch(r"\d+x", w) and len(w) <= 3:
            out.extend(_number(int(w[:-1])).split() + ["x"])
        else:
            out.append(w)
    joined = " " + " ".join(out) + " "
    for a, b in _SAME:
        joined = joined.replace(f" {a} ", f" {b} ")
    return joined.split()


def word_errors(ref: str, hyp: str) -> tuple[int, int]:
    """(words wrong: substitutions + insertions + deletions, words in the line)."""
    r, h = norm_words(ref), norm_words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def read_any(path: Path) -> np.ndarray:
    """A wav as 16 kHz mono float32."""
    import wave
    from scipy.signal import resample_poly
    with wave.open(str(path)) as w:
        ch, rate, sw = w.getnchannels(), w.getframerate(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    a = np.frombuffer(raw, np.int16).astype(np.float32) / 32768 if sw == 2 else \
        (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    a = a.reshape(-1, ch).mean(axis=1)
    if rate != R:
        g = np.gcd(rate, R)
        a = resample_poly(a, R // g, rate // g).astype(np.float32)
    return a.astype(np.float32)


def background(name: str, seconds: float) -> np.ndarray:
    parts = [read_any(ROOT / "models" / p) for p in BGS[name]]
    a = np.concatenate(parts)
    a = a / (np.sqrt(np.mean(a ** 2)) + 1e-9) * 0.1              # -20 dBFS, like a song
    reps = int(np.ceil(seconds * R / len(a)))
    return np.tile(a, reps)[: int(seconds * R)].astype(np.float32)


def active_power(clip: np.ndarray) -> float:
    fr = clip[: len(clip) // 320 * 320].reshape(-1, 320)
    e = (fr ** 2).mean(axis=1)
    return float(e[e >= e.max() * 10 ** (-3.5)].mean())


def echo_path(ref: np.ndarray, kind: str, seed: int) -> np.ndarray:
    """What the mic hears of the PC's sound: speaker band, room, (nonlin: a speaker that
    squashes peaks and a mic gain that drifts)."""
    from scipy.signal import butter, fftconvolve, sosfilt
    rng = np.random.default_rng(seed)
    x = ref
    if kind in ("nonlin", "clip"):
        peak = np.percentile(np.abs(x), 99.9) + 1e-9
        x = np.tanh(2.0 * x / peak) * peak / 2.0                  # ~3-6 dB off the peaks
    x = sosfilt(butter(2, [150, 7000], btype="band", fs=R, output="sos"), x)
    n = int(0.3 * R)
    t = np.arange(n) / R
    ir = rng.standard_normal(n) * np.exp(-6.9 * t / 0.35) * 0.25
    ir[:int(0.002 * R)] = 0
    ir[int(0.002 * R)] = 1.0
    for _ in range(6):                                           # early reflections
        ir[rng.integers(int(0.004 * R), int(0.03 * R))] += rng.uniform(-0.5, 0.5)
    y = fftconvolve(x, ir)[: len(x)]
    if kind in ("nonlin", "agc"):
        tt = np.arange(len(y)) / R
        y = y * 10 ** (3.0 * np.sin(2 * np.pi * tt / 7.0 + rng.uniform(0, 6)) / 20)
    return y.astype(np.float32)


def scene(clips: list[np.ndarray], bg: str, ser_db: float | None, path: str, seed: int = 0):
    """(mic, reference, [(start, end)] of each clip in samples). ser_db None: the PC
    plays nothing (the reference is silence)."""
    starts, pos = [], int(WARM_S * R)
    for c in clips:
        pos += int(GAP_BEFORE * R)
        starts.append((pos, pos + len(c)))
        pos += len(c) + int(GAP_AFTER * R)
    total = pos + BLOCK * 4
    voice = np.zeros(total, np.float32)
    for (s, e), c in zip(starts, clips):
        voice[s:e] += c
    rng = np.random.default_rng(seed + 7)
    noise = (rng.standard_normal(total) * 10 ** (-75 / 20)).astype(np.float32)
    if ser_db is None:
        ref = np.zeros(total, np.float32)
        mic = voice + noise
    else:
        ref = background(bg, total / R)
        echo = echo_path(ref, path, seed)
        p_voice = float(np.median([active_power(c) for c in clips]))
        echo *= np.sqrt(p_voice / (np.mean(echo ** 2) * 10 ** (ser_db / 10)))
        mic = voice + echo + noise
    peak = float(np.abs(mic).max())
    if peak > 0.7:                                               # the mic's gain settles
        mic = mic * (0.7 / peak)
    return mic.astype(np.float32), ref, starts


# ---- pipelines ----------------------------------------------------------------------

class Raw:
    def __init__(self, far):
        self.far = far

    def process(self, x):
        self.far.pop(len(x))
        return x


def make_pipe(name: str, far):
    from jarvis import aec
    if name == "raw":
        return Raw(far)
    if name == "aec3":
        return aec.EchoCancel(far, mode="always")
    if name == "aec3_aligned":
        return aec.AlignedEcho(far, mode="always", engine="aec3")
    if name == "kalman":                           # 50% overlap, linear only
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=512, taps=12,
                               nl_taps=0)
    if name == "kalman_nl":                        # + the cubed reference (loud speakers)
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=512, taps=12,
                               nl_taps=4)
    if name == "kalman_nl_res":                    # + the residual suppressor
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=512, taps=12,
                               nl_taps=4, res=1.0, gmin=0.1)
    if name == "k1024":                            # 75% overlap: better per-band filters
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=1024, taps=10,
                               nl_taps=4)
    if name == "k1024_lin":
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=1024, taps=10,
                               nl_taps=0)
    if name == "k1024_res":                        # + the leak-sized residual suppressor
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=1024, taps=10,
                               nl_taps=4, res=1.0, gmin=0.1)
    if name == "k1024_res2":
        return aec.AlignedEcho(far, mode="always", engine="kalman", n_fft=1024, taps=10,
                               nl_taps=4, res=2.0, gmin=0.1)
    if name.startswith("kalman:"):                 # kalman:key=val+key=val (tuning runs)
        kw = {k: float(v) if "." in v or "e" in v else int(v)
              for k, v in (p.split("=") for p in name.split(":", 1)[1].split("+") if p)}
        return aec.AlignedEcho(far, mode="always", engine="kalman", **kw)
    raise ValueError(name)


def run_pipe(name: str, mic: np.ndarray, ref: np.ndarray, lead_s: float = 0.36,
             jitter_s: float = 0.008, stall_every: int = 0, seed: int = 0):
    """The live timing: before each 80 ms mic block the loopback has pushed the reference
    up to LEAD ahead of the echo (in 10 ms packets, +- jitter); the mic thread then cleans
    the block. stall_every: every Nth block the loopback is 60 ms late (a busy GIL)."""
    from jarvis.aec import FarQueue
    rng = np.random.default_rng(seed + 11)
    far = FarQueue()
    p = make_pipe(name, far)
    out, fed, spent = [], 0, 0.0
    lead = int(lead_s * R)
    for k in range(len(mic) // BLOCK):
        target = (k + 1) * BLOCK + lead + int(rng.uniform(-jitter_s, jitter_s) * R)
        if stall_every and k % stall_every == stall_every - 1:
            target -= int(0.06 * R)
        target = min(len(ref), target // 160 * 160)
        while fed + 160 <= target:
            far.push("dev", R, ref[fed:fed + 160])
            fed += 160
        t0 = time.perf_counter()
        y = p.process(mic[k * BLOCK:(k + 1) * BLOCK])
        spent += time.perf_counter() - t0
        out.append(np.asarray(y, np.float32))
    y = np.concatenate(out)
    info = {"ms_per_s": spent / (len(y) / R) * 1000, "underflows": far.underflows,
            "latency": int(getattr(p, "latency", 0))}
    f = getattr(p, "finder", None)
    if f is not None:
        info["delay_ms"] = None if f.delay is None else round(f.delay / R * 1000, 1)
    return y, info


# ---- scoring ------------------------------------------------------------------------

_models = {}


def _load():
    if not _models:
        try:                                       # a background job on his PC
            import psutil
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass
        from jarvis.config import load_config
        from jarvis.wake_train import _stock_scorer
        from jarvis.wakeword import PersonalWake
        stock, level = _stock_scorer(load_config())
        _models.update(stock=stock, level=level, personal=PersonalWake())
    return _models


def score_stream(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    m = _load()
    from jarvis.wakeword import scan
    return m["stock"](y), scan(y, m["personal"])


def per_clip(stock, mine, starts, lat: int = 0):
    """Best score of each model from a clip's start to 0.5 s after its end."""
    got = []
    for s, e in starts:
        a, b = (s + lat) // BLOCK, (e + lat + int(0.5 * R)) // BLOCK + 1
        got.append((float(stock[a:b].max()), float(mine[a:b].max())))
    return got


def false_events(stock, mine, level, trig, starts, lat: int = 0, play: float = 0.5):
    """Music-only moments (away from his clips) where a wake rule would fire, 1.5 s apart:
    his model >= play (PLAY_TRIGGER, the music path), >= trig, the stock model >= level."""
    keep = np.ones(len(mine), bool)
    keep[: int(WARM_S * R) // BLOCK] = False                      # the canceller warms up
    for s, e in starts:
        keep[max(0, (s + lat) // BLOCK - 2):(e + lat + int(2.2 * R)) // BLOCK + 1] = False

    def count(hit):
        n, last = 0, -99
        for i in np.flatnonzero(hit & keep):
            if i - last > 19:
                n, last = n + 1, i
        return n
    mins = keep.sum() * BLOCK / R / 60
    return {"play": count(mine >= play), "mine": count(mine >= trig),
            "stock": count(stock >= level), "minutes": round(mins, 2)}


def job(args):
    bg, ser, path, pipes, clip_files, lead_s, stall = args
    from jarvis.testaudio import read_wav
    clips = [read_wav(Path(f)) for f in clip_files]
    mic, ref, starts = scene(clips, bg, ser, path)
    m = _load()
    res = {"bg": bg, "ser": ser, "path": path, "lead_s": lead_s, "stall": stall, "pipes": {}}
    scores = {}
    for name in pipes:
        y, info = run_pipe(name, mic, ref, lead_s=lead_s, stall_every=stall)
        lat = info["latency"]                    # KalmanEcho's output is this many samples late
        st, mi = score_stream(y)
        scores[name] = (st, mi, lat)
        if ser is not None:                      # echo taken out, on the music alone
            keep = np.ones(len(y), bool)
            keep[: int(WARM_S * R)] = False
            for s, e in starts:
                keep[max(0, s - R // 4):e + lat + R // 2] = False
            n = min(len(y) - lat, len(mic))
            k = keep[:n]
            info["removed_db"] = round(float(10 * np.log10(
                np.mean(mic[:n][k] ** 2) / (np.mean(y[lat:lat + n][k] ** 2) + 1e-15))), 1)
        res["pipes"][name] = {"clips": per_clip(st, mi, starts, lat),
                              "false": false_events(st, mi, m["level"],
                                                    m["personal"].threshold, starts, lat),
                              **info}
    for a, b in DUALS:
        if a in scores and b in scores:
            sa, ma, la = scores[a]
            sb, mb, lb = scores[b]
            if la != lb:                                      # line the blocks up
                sh = int(round((lb - la) / BLOCK))
                sb, mb = sb[sh:], mb[sh:]
            n = min(len(sa), len(sb))
            st, mi = np.maximum(sa[:n], sb[:n]), np.maximum(ma[:n], mb[:n])
            res["pipes"][f"{a}|{b}"] = {
                "clips": per_clip(st, mi, starts, la),
                "false": false_events(st, mi, m["level"], m["personal"].threshold,
                                      starts, la)}
    res["level"], res["trig"] = m["level"], m["personal"].threshold
    return res


def phrase_items() -> list[tuple[str, str]]:
    """His phrase-training lines ("Hey Jarvis, open Think School on YouTube."), audio + text."""
    rows = [json.loads(line) for line in (ROOT / "data" / "phrase_train" / "index.jsonl")
            .read_text("utf-8").splitlines() if line.strip()]
    return [(str(ROOT / "data" / "phrase_train" / r["audio"]), r["text"]) for r in rows
            if r.get("audio") and r.get("text") and r.get("quality", "ok") == "ok"
            and (ROOT / "data" / "phrase_train" / r["audio"]).exists()]


def stt_job(args):
    """Words heard right (Parakeet, on the CPU) through each pipeline: what the rules ask
    to measure, not only the echo removed (2026-11-17: AEC3 made the words worse)."""
    bg, ser, path, pipes, items, lead_s = args
    import sherpa_onnx
    from jarvis.config import final_dirs, load_config
    from jarvis.testaudio import read_wav
    _load()                                           # low priority, like the wake jobs
    fd = final_dirs(load_config()["stt"])[0]
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(fd / "encoder.int8.onnx"), decoder=str(fd / "decoder.int8.onnx"),
        joiner=str(fd / "joiner.int8.onnx"), tokens=str(fd / "tokens.txt"),
        model_type="nemo_transducer", num_threads=2)
    clips = [read_wav(Path(f)) for f, _ in items]
    mic, ref, starts = scene(clips, bg, ser, path)
    res = {"bg": bg, "ser": ser, "path": path, "pipes": {}}
    for name in pipes:
        y, info = run_pipe(name, mic, ref, lead_s=lead_s)
        lat = info["latency"]
        wrong = words = 0
        for (s, e), (_, text) in zip(starts, items):
            st = rec.create_stream()
            st.accept_waveform(R, y[max(0, s + lat - R // 5):e + lat + int(0.3 * R)])
            rec.decode_stream(st)
            w, n = word_errors(text, st.result.text)
            wrong, words = wrong + w, words + n
        res["pipes"][name] = {"wer": wrong / max(1, words), "words": words}
    return res


# ---- report -------------------------------------------------------------------------

def table(results: list[dict], what: str) -> str:
    """what: "trig" (his model >= trigger), "play" (>= 0.5), "stock", "med" (median of his
    model's best)."""
    names = []
    for r in results:
        for n in r["pipes"]:
            if n not in names:
                names.append(n)
    cols = sorted({(r["bg"], r["path"], r["ser"] if r["ser"] is not None else 99)
                   for r in results}, key=lambda c: (c[0], c[1], -c[2]))
    head = f"{'':18s}" + "".join(f"{(b[:4] + '/' + p[:3] + ('' if s == 99 else f'{s:+d}')):>12s}"
                                 for b, p, s in cols)
    lines = [head]
    for n in names:
        row = f"{n:18s}"
        for b, p, s in cols:
            r = next((r for r in results if (r["bg"], r["path"],
                                             r["ser"] if r["ser"] is not None else 99)
                      == (b, p, s)), None)
            if r is None or n not in r["pipes"]:
                row += f"{'-':>12s}"
                continue
            c = np.array(r["pipes"][n]["clips"])
            if what == "trig":
                v = f"{(c[:, 1] >= r['trig']).mean() * 100:.0f}%"
            elif what == "play":
                v = f"{(c[:, 1] >= 0.5).mean() * 100:.0f}%"
            elif what == "stock":
                v = f"{(c[:, 0] >= r['level']).mean() * 100:.0f}%"
            elif what == "any":
                v = f"{((c[:, 1] >= r['trig']) | (c[:, 0] >= r['level'])).mean() * 100:.0f}%"
            elif what == "false":
                f = r["pipes"][n]["false"]
                v = f"{f['play']}/{f['mine']}/{f['stock']}"
            else:
                v = f"{np.median(c[:, 1]):.2f}"
            row += f"{v:>12s}"
        lines.append(row)
    return "\n".join(lines)


def main_stt(a, out: Path) -> None:
    items = phrase_items()
    levels = [-10] if a.smoke else [int(v) for v in a.levels.split(",")]
    bgs = ["song"] if a.smoke else a.bgs.split(",")
    paths = ["room"] if a.smoke else a.paths.split(",")
    if a.smoke:
        items = items[:3]
    pipes = a.pipes.split(",")
    jobs = [(bg, ser, path, pipes, items, a.lead) for bg in bgs for path in paths
            for ser in levels]
    print(f"{len(items)} lines, {len(jobs)} scenes x {len(pipes)} pipelines", flush=True)
    t0 = time.time()
    if a.jobs > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=a.jobs) as ex:
            results = list(ex.map(stt_job, jobs))
    else:
        results = [stt_job(j) for j in jobs]
    (out / "results_stt.json").write_text(json.dumps(results, indent=1))
    cols = [(r["bg"], r["path"], r["ser"]) for r in results]
    print("\nwords wrong (Parakeet) on his phrase lines, by background/path/SER dB")
    print(f"{'':16s}" + "".join(f"{b[:4] + '/' + p[:3] + f'{s:+d}':>13s}" for b, p, s in cols))
    for n in pipes:
        print(f"{n:16s}" + "".join(f"{r['pipes'][n]['wer'] * 100:12.1f}%" for r in results))
    print(f"({time.time() - t0:.0f} s; results in {out})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clips", type=int, default=50)
    ap.add_argument("--levels", default=",".join(map(str, LEVELS)))
    ap.add_argument("--bgs", default="song,video")
    ap.add_argument("--paths", default="room,nonlin")
    ap.add_argument("--pipes", default=",".join(PIPES))
    ap.add_argument("--lead", type=float, default=0.36, help="reference lead, seconds")
    ap.add_argument("--stall", type=int, default=0, help="loopback 60 ms late every Nth block")
    ap.add_argument("--silent", action="store_true", help="also the PC playing nothing")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--smoke", action="store_true", help="2 clips, -10 dB, song, room")
    ap.add_argument("--stt", action="store_true",
                    help="words heard right (Parakeet) on his phrase-training lines instead")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    a = ap.parse_args()
    out = Path(a.out)
    if (ROOT / "data") in out.resolve().parents or out.resolve() == ROOT / "data":
        sys.exit("--out must not be under data/")
    out.mkdir(parents=True, exist_ok=True)
    if a.stt:
        return main_stt(a, out)
    files = sorted(str(f) for f in (ROOT / "data" / "wake_train").glob("pos_[0-9]*.wav"))
    if a.smoke:
        files, levels, bgs, paths = files[:2], [-10], ["song"], ["room"]
    else:
        files = files[: a.clips]
        levels = [int(v) for v in a.levels.split(",")]
        bgs, paths = a.bgs.split(","), a.paths.split(",")
    pipes = a.pipes.split(",")
    jobs = [(bg, ser, path, pipes, files, a.lead, a.stall)
            for bg in bgs for path in paths for ser in levels]
    if a.silent:
        jobs.append(("song", None, "room", pipes, files, a.lead, a.stall))
    print(f"{len(files)} clips, {len(jobs)} scenes x {len(pipes)} pipelines, "
          f"lead {a.lead * 1000:.0f} ms", flush=True)
    t0 = time.time()
    results = []
    if a.jobs > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=a.jobs) as ex:
            for r in ex.map(job, jobs):
                results.append(r)
                print(f"  done {r['bg']}/{r['path']}/{r['ser']} ({time.time() - t0:.0f} s)",
                      flush=True)
    else:
        for j in jobs:
            results.append(job(j))
            print(f"  done {j[0]}/{j[2]}/{j[1]} ({time.time() - t0:.0f} s)", flush=True)
    tag = f"lead{int(a.lead * 1000)}" + (f"_stall{a.stall}" if a.stall else "")
    (out / f"results_{tag}.json").write_text(json.dumps(results, indent=1))
    r0 = results[0]
    print(f"\nhis model's trigger {r0['trig']:.3f}, PLAY_TRIGGER 0.5, stock level "
          f"{r0['level']:.2f}; columns: background/path/SER dB (his voice vs the PC's "
          "sound at the mic)")
    for what, title in (("trig", "his model >= trigger (the normal wake)"),
                        ("play", "his model >= 0.5 (the over-music path, PLAY_TRIGGER)"),
                        ("stock", "stock model >= its level"),
                        ("med", "median of his model's best score per clip"),
                        ("false", "false events on the music alone: >=0.5 / >=trigger / "
                                  "stock (counts)")):
        print(f"\n{title}\n{table(results, what)}")
    print("\nCPU per second of audio (ms), underflows, delay found:")
    for name in pipes:
        ms = [r["pipes"][name]["ms_per_s"] for r in results if name in r["pipes"]]
        un = [r["pipes"][name]["underflows"] for r in results if name in r["pipes"]]
        dl = [r["pipes"][name].get("delay_ms") for r in results if name in r["pipes"]]
        rm = [r["pipes"][name].get("removed_db") for r in results if name in r["pipes"]]
        rm = [v for v in rm if v is not None]
        print(f"  {name:14s} {np.median(ms):6.1f} ms/s  underflows {int(np.sum(un))}  "
              f"echo removed {min(rm) if rm else 0:.1f}..{max(rm) if rm else 0:.1f} dB  "
              f"delays {sorted({d for d in dl if d is not None})[:6]}")
    mins = results[0]["pipes"][pipes[0]]["false"]["minutes"]
    print(f"\n(false events counted over {mins} min of music per scene; "
          f"{time.time() - t0:.0f} s in all; results in {out})")


if __name__ == "__main__":
    main()
