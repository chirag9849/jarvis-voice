"""Learns from a phrase-training batch (jarvis.phrase_train), in the background.

    .venv\\Scripts\\python -m jarvis.phrase_learn --learn              (every batch not
                                                                      learnt yet)
    .venv\\Scripts\\python -m jarvis.phrase_learn --learn --batch 20261118-0215

The recorder starts it as a separate low-priority process (design note: "build
this 40-training thing in the background"), so Jarvis can run meanwhile. What each part
can honestly learn from his clips:

- Wake word (a real retrain, only kept if better): the "Hey Jarvis" at the start of each
  line is found with the stock and personal wake models scored live-style (the listener's
  own rule), cut at the quiet gap after "Jarvis", and saved as data/wake_train/
  pos_phrase_<batch>_NN.wav, where wake_train.training_data() picks it up. What follows the
  cut never becomes a positive; it becomes his ordinary talk (neg_phrase_..., "not Hey
  Jarvis") only when no hearing has a second "Jarvis" and the stock model stayed quiet;
  lines without "Hey Jarvis" (answers, "allowed, allowed", his talk) likewise, never
  "terminate" (the stop word's training reads the wake talk as "not terminate"). Then a
  retrain holding wake_train's RETRAIN_MUTEX: wakeword.calibrate on everything, plus a fair
  test on this batch's lines (two halves: a model trained without one half is compared
  with the current model on that half). The new model replaces the current one only if it
  catches more of his new lines with no more false fires (or as many with fewer), and
  wake_train's own held-out check passes. The current model is backed up first.
- Stop word: "terminate" lines are saved as data/stop_train/pos_phrase_... for the next
  terminate training (`python -m jarvis.stop_train --retrain`); no retrain here.
- ElevenLabs Scribe can't be trained: the names in the lines go into memory.names
  (memory.add_name; Scribe's keyterms and the name snapping come from there). The recorder
  adds them while Jarvis is off; no duplicates, and nothing is pushed out when the list
  (memory.MAX_NAMES) is full: the report says what didn't fit.
- Whisper and Scribe are scored, not trained here: every clip through a whisper-server of
  our own running the model Jarvis uses (read from the config at run time: turbo since
  2026-11-18 02:00), on a free port, up only for those seconds, and through scribe.py's
  own code path with the names before and after the batch's names. Words wrong per
  model, which lines, which names. Whisper's own fine-tune (another tool) runs last when
  its training venv exists (WHISPER_IMPROVE).
- Rule 31 (design note): nothing on the graphics card while a GPU game runs
  (jarvis.games). The whisper-server and the fine-tune wait for the game to end (at most
  2 h, then the report says so); a game starting meanwhile stops them at once. The wake
  retrain and Scribe don't use the graphics card.
- The brain: bench_cases() gives scripts/bench_brain.py the lines with what Jarvis should
  do, as clean text and as Scribe / Whisper really heard them.

Writes data/phrase_train/<batch>/report.json, a row in history.jsonl and
last_summary.json (one line for the box, "shown": false until take_summary()).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import phrase_train as pt
from .config import DATA_DIR, DEFAULTS, ROOT, load_config
from .phrase_lines import (BATCH_1, Line, check_args, command_text, fixed_phrase_ok,
                           line_from_row)

log = logging.getLogger("jarvis")
RATE, STEP = 16000, 1280
LEARN_MUTEX = "Local\\JarvisPhraseLearn"
RETRAIN_MUTEX = "Local\\JarvisWakeRetrain"          # = wake_train.RETRAIN_MUTEX
SKIP_PORTS = {8765, 8766, 8767, 8775}               # Relay server, Jarvis's model servers
GPU_FREE_MB = 2000                                  # a whisper model needs 0.6-1.5 GB
STOCK_QUIET = 0.1                                   # = wakelearn STOCK_MAX
# Owner's rule 31 (2026-11-18 02:08): nothing of Jarvis's on the graphics card while a
# GPU-heavy game runs. The whisper-server and the Whisper fine-tune wait for the game to
# end (checked every GAME_CHECK_S), at most GAME_WAIT_S in all, then give up and say so.
GAME_CHECK_S = 30.0
GAME_WAIT_S = 2 * 3600
# The Whisper fine-tune (another helper's script). One constant: {folder} = the batch
# folder's full path.
WHISPER_IMPROVE = [str(Path.home() / "Jarvis" / "train" / "venv" / "Scripts" / "python.exe"),
                   str(ROOT / "scripts" / "whisper_improve.py"), "--batch", "{folder}"]
WHISPER_IMPROVE_TIMEOUT = 4 * 3600
SUMMARY = "last_summary.json"
# "Jarvis" as the hearings write it (listener._JARVIS); "Travis" is a name in the lines.
_JARVIS_WORD = re.compile(r"\b(?:jarvis|javis|jarvas|jarves|jervis|jarvish|jarviz|jarviza|"
                          r"jaravis|jarwis)\b")


@dataclass
class Places:
    out: Path
    wake_out: Path
    stop_out: Path
    memory: Path
    model_file: Path
    wake_report: Path

    @classmethod
    def default(cls) -> "Places":
        from . import stopword, wake_train, wakeword
        return cls(pt.OUT, wake_train.OUT, stopword.OUT, DATA_DIR / "memory.json",
                   wakeword.MODEL_FILE, wake_train.REPORT)


# ---- scoring words ---------------------------------------------------------------------------

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORD = {"1st": "first", "2nd": "second", "3rd": "third", "4th": "fourth", "5th": "fifth",
        "6th": "sixth", "7th": "seventh", "8th": "eighth", "9th": "ninth", "10th": "tenth"}
# Spelling, not hearing: written either way, counted the same.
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
        from .hinglish import romanize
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


def _compact(text: str) -> str:
    return "".join(norm_words(text))


def names_missed(names, heard: str) -> list[str]:
    """The names this hearing didn't get (spaces and punctuation don't matter)."""
    got = _compact(heard)
    return [n for n, _ in names if _compact(n) and _compact(n) not in got]


def jarvis_words(text: str) -> int:
    try:
        from .hinglish import romanize
        text = romanize(text or "")
    except Exception:
        pass
    return len(_JARVIS_WORD.findall((text or "").lower()))


# ---- the hearings ------------------------------------------------------------------------------


class NamesView:
    """A fixed list of names in memory's shape (scribe.keyterms calls known_names())."""

    def __init__(self, names):
        self._names = [str(n) for n in names]

    def known_names(self) -> list[str]:
        return list(self._names)


def scribe_hear(sc, audio: np.ndarray, names, timeout: float = 20.0) -> tuple[str, str]:
    """(text, "realtime" | "batch") through scribe.py's own path, whichever it has (it was
    being changed to realtime streaming while this was written). Raises on failure."""
    view = NamesView(names)
    if getattr(sc, "live", False) and hasattr(sc, "open_live"):
        call = sc.open_live(view)
        done = False
        try:
            for i in range(0, len(audio), STEP):
                call.feed(audio[i:i + STEP])
            call.finish()
            done = bool(call.wait(timeout))
            if not done:
                raise RuntimeError(f"no answer in {timeout:g} s")
            if getattr(call, "skipped", ""):
                raise RuntimeError(f"skipped ({call.skipped})")
            if getattr(call, "error", None) is not None:
                raise RuntimeError(str(call.error))
            return str(call.text or "").strip(), "realtime"
        finally:
            try:
                call.close() if done else call.cancel("phrase training gave up")
            except Exception:
                pass
    if hasattr(sc, "transcribe"):
        terms = sc.keyterms(view) if hasattr(sc, "keyterms") else []
        return str(sc.transcribe(audio, terms)).strip(), "batch"
    raise RuntimeError("scribe.py has neither open_live nor transcribe")


def free_port() -> int:
    for _ in range(20):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in SKIP_PORTS:
            return port
    raise RuntimeError("no free port")


def gpu_free_mb() -> int | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True,
                           timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        return int(r.stdout.strip().splitlines()[0])
    except Exception:
        return None


def _games():
    """jarvis.games, or None if it's missing or broken (then there's never a game)."""
    try:
        from . import games
        return games
    except Exception:
        return None


def game_running(games=None) -> str | None:
    """The GPU-heavy game running now, else None (any error counts as no game)."""
    games = games if games is not None else _games()
    if games is None:
        return None
    try:
        if hasattr(games, "gpu_game"):
            name = games.gpu_game()
            return str(name) if name else None
        return "a game" if games.is_gaming() else None
    except Exception:
        log.debug("phrase training: couldn't tell whether a game runs", exc_info=True)
        return None


def wait_no_game(games=None, limit_s: float = GAME_WAIT_S, every_s: float = GAME_CHECK_S,
                 sleep=time.sleep, clock=time.monotonic) -> tuple[bool, float, str]:
    """Wait (sleeping, at low priority) until no GPU game runs. (free, seconds waited,
    the game's name if it gave up after limit_s)."""
    t0 = clock()
    game = game_running(games)
    while game:
        if clock() - t0 >= limit_s:
            return False, clock() - t0, game
        sleep(every_s)
        game = game_running(games)
    return True, clock() - t0, ""


def jarvis_whisper_model(cfg: dict) -> str:
    """The model Jarvis hears English with (whisper.py: setup "one" = `model`, turbo
    since 2026-11-18 02:00; "two" = `large_model`), read at run time."""
    w = cfg["stt"]["whisper"]
    two = str(w.get("setup", "one")).strip().lower() == "two"
    return str(w.get("large_model") if two and w.get("large_model") else w.get("model"))


class WhisperUnavailable(RuntimeError):
    """No Whisper for the rest of this run (GPU memory, a game for 2 h, a failed start)."""


class LocalWhisper:
    """Jarvis's own Whisper model (jarvis_whisper_model) in a whisper-server of ours on a
    free port: started on the first clip, stopped by close() (learn_batch calls it right
    after the Whisper part), so it holds the graphics card only for those seconds. Never
    while a GPU game runs (a design rule): before each clip it checks; a game stops the server
    at once, waits for the game to end (at most GAME_WAIT_S in all) and starts it again.
    Call it with 16 kHz audio -> text."""

    def __init__(self, cfg: dict, games=None, sleep=time.sleep, clock=time.monotonic,
                 factory=None, free_mb=gpu_free_mb, limit_s: float = GAME_WAIT_S):
        self.cfg = cfg
        self.model = jarvis_whisper_model(cfg)
        self.model_name = Path(self.model).name
        self.games = games if games is not None else _games()
        self.sleep, self.clock, self.free_mb, self.limit_s = sleep, clock, free_mb, limit_s
        self._factory = factory
        self.server = None
        self.waited_s = 0.0
        self.paused = 0                    # times a game stopped it
        self.why = ""                      # why it's unavailable, if it is

    def _make(self):
        if self._factory is not None:
            return self._factory
        from .whisper import Whisper

        def make(wcfg):
            return Whisper(wcfg)
        return make

    def _start(self) -> None:
        free = self.free_mb()
        if free is not None and free < GPU_FREE_MB:
            raise WhisperUnavailable(f"not enough free GPU memory ({free} MB)")
        # One server, Jarvis's model, no game watcher of its own (this class checks).
        wcfg = dict(self.cfg["stt"]["whisper"], setup="one", model=self.model,
                    port=free_port(), hindi=False, game_pause=False, timeout=20.0)
        server = self._make()(wcfg)
        try:
            server.start(wait_s=90)
        except Exception as e:
            try:
                server.stop()
            except Exception:
                pass
            raise WhisperUnavailable(f"whisper-server didn't start ({e})") from None
        self.server = server
        log.info("phrase training: whisper-server up (%s)", self.model_name)

    def _game_check(self) -> None:
        if not game_running(self.games):
            return
        if self.server is not None:
            self.paused += 1
            log.info("phrase training: a game is running; whisper-server stopped")
        self.close()
        ok, waited, game = wait_no_game(self.games, max(0.0, self.limit_s - self.waited_s),
                                        sleep=self.sleep, clock=self.clock)
        self.waited_s += waited
        if not ok:
            raise WhisperUnavailable(f"{game} kept the graphics card for "
                                     f"{round(self.limit_s / 3600, 1):g} h, so Whisper "
                                     "wasn't scored")

    def __call__(self, audio: np.ndarray) -> str:
        if self.why:
            raise WhisperUnavailable(self.why)
        try:
            self._game_check()
            if self.server is None:
                self._start()
        except WhisperUnavailable as e:
            self.why = str(e)
            self.close()
            raise
        from .whisper import looks_made_up
        text = self.server.transcribe(audio, timeout=30)
        return "" if looks_made_up(text) else text

    def close(self) -> None:
        if self.server is not None:
            try:
                self.server.stop()
            finally:
                self.server = None


# ---- the wake word in a line ---------------------------------------------------------------------


class WakeKit:
    """The stock and personal wake models scored the way the listener scores the mic."""

    def __init__(self, cfg: dict, model_path: Path | None = None, _stock=None):
        from . import wakeword
        from .wake_train import _stock_scorer
        self.stock, self.level = _stock if _stock else _stock_scorer(cfg)
        path = model_path or wakeword.MODEL_FILE
        self.model = wakeword.PersonalWake(path) if Path(path).exists() else None
        floor = float(cfg["wake"].get("min_gate", 0.03))
        self.T = self.model.threshold if self.model else 1.01
        self.gate = max(self.model.gate, floor) if self.model else 1.01
        self.cfg = cfg

    def scores(self, audio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        from .wakeword import scan
        s = np.asarray(self.stock(audio), np.float32)
        p = scan(audio, self.model) if self.model else np.zeros(len(s), np.float32)
        n = min(len(p), len(s))
        return np.asarray(p[:n], np.float32), s[:n]

    def with_model(self, path: Path) -> "WakeKit":
        return WakeKit(self.cfg, path, _stock=(self.stock, self.level))


def _fires(p, s, T, gate, level) -> np.ndarray:
    return ((np.asarray(p) >= T) & (np.asarray(s) >= gate)) | (np.asarray(s) >= level)


def scan_line(kit, clip: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(personal, stock, fired, window end in clip samples) per 80 ms step, with the
    clip's own quiet in front (as the always-on stream has) and after."""
    quiet = clip[:int(0.3 * RATE)]
    lead = np.resize(quiet if len(quiet) else np.zeros(1, np.float32), RATE).astype(np.float32)
    audio = np.concatenate([lead, clip, lead[:int(0.8 * RATE)]]).astype(np.float32)
    p, s = kit.scores(audio)
    ends = (np.arange(len(p)) + 1) * STEP - len(lead)
    return p, s, _fires(p, s, kit.T, kit.gate, kit.level), ends


def _valley(clip: np.ndarray, anchor: int, onset: int) -> int | None:
    """The quiet gap between "Jarvis" and the next word near where the models reacted:
    the quietest 60 ms in [anchor - 0.5 s, anchor + 0.35 s], at most a quarter of the
    loudest moment before it. None when there's no clear gap."""
    hop = 320
    e = pt._frames(clip, hop)
    sm = np.convolve(e, np.ones(3) / 3, mode="same")
    lo = max(onset + int(0.35 * RATE), anchor - int(0.5 * RATE)) // hop
    hi = min(len(clip), anchor + int(0.35 * RATE)) // hop
    if hi - lo < 2:
        return None
    j = lo + int(np.argmin(sm[lo:hi]))
    head_peak = float(e[onset // hop: j].max()) if j > onset // hop else 0.0
    if head_peak <= 0 or sm[j] > 0.25 * head_peak:
        return None
    return int(j * hop + hop // 2)


def find_wake(kit, clip: np.ndarray) -> dict:
    """Where the "Hey Jarvis" at the start of a line ends, as the listener would find it.
    {"caught": the listener's rule fired on it, "located", "cut" (sample), "why",
    "stock_max", "personal_max", "head_ok"}."""
    p, s, fired, ends = scan_line(kit, clip)
    onset = pt.speech_span(clip)[0]
    region = (ends >= onset + int(0.3 * RATE)) & (ends <= onset + int(2.8 * RATE))
    out = {"caught": False, "located": False, "cut": None, "why": "",
           "stock_max": round(float(s[region].max()), 3) if region.any() else 0.0,
           "personal_max": round(float(p[region].max()), 3) if region.any() else 0.0}
    hits = np.nonzero(fired & region)[0]
    if len(hits):
        k, out["caught"] = int(hits[0]), True
    elif region.any() and (out["personal_max"] >= 0.5 or out["stock_max"] >= STOCK_QUIET):
        idx = np.nonzero(region)[0]
        k = int(idx[np.argmax(p[idx])] if out["personal_max"] >= 0.5 else idx[np.argmax(s[idx])])
    else:
        out["why"] = "the wake models didn't react"
        return out
    cut = _valley(clip, int(ends[k]), onset)
    if cut is None:
        out["why"] = "no clear pause after \"Jarvis\""
        return out
    a, b = pt.speech_span(clip[:cut])
    if not 0.35 <= (b - a) / RATE <= 1.8:
        out["why"] = "the part before the pause isn't \"Hey Jarvis\"-sized"
        return out
    # Every wake line has a command after "Hey Jarvis": a cut with nothing loud after it
    # is at the end of the whole line (the models reacted late), never a wake word.
    e = pt._frames(clip)
    after = e[cut // 320:] >= 0.1 * e.max()
    if after.sum() * 320 < int(0.25 * RATE):
        out["why"] = "nothing said after the cut"
        return out
    hp, hs, _, _ = scan_line(kit, clip[:cut])
    keeps = (out["personal_max"] >= 0.5 and hp.max(initial=0) >= 0.7 * out["personal_max"]) or \
            (out["stock_max"] >= STOCK_QUIET and hs.max(initial=0) >= 0.7 * out["stock_max"])
    if not keeps:
        out["why"] = "the cut lost the wake word"
        return out
    out.update(located=True, cut=int(cut), head_ok=True)
    return out


def line_fires(kit, clip: np.ndarray, cut: int | None) -> tuple[bool | None, bool]:
    """(caught the wake word, fired on his talk): a wake line's "Hey Jarvis" must fire
    before cut + 0.3 s; the command after it is scored on its own, with fresh models (the
    listener resets them at a wake, so the wake's own afterglow is no false fire). A line
    with no wake word must not fire at all (caught is None)."""
    _, _, fired, ends = scan_line(kit, clip)
    if cut is None:
        return None, bool(fired.any())
    onset = pt.speech_span(clip)[0]
    head = (ends >= onset + int(0.3 * RATE)) & (ends <= cut + int(0.3 * RATE))
    _, _, tail_fired, _ = scan_line(kit, clip[cut + int(0.08 * RATE):])
    return bool((fired & head).any()), bool(tail_fired.any())


# ---- the retrain ------------------------------------------------------------------------------------


@contextmanager
def named_mutex(name: str, wait_s: float = 0.0, poll: float = 5.0, sleep=time.sleep):
    """Own a Windows named mutex (wait up to wait_s); yields True if we got it. Closed on
    the way out, so the next process can have it."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = (ctypes.c_void_p,)
    k32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
    deadline = time.monotonic() + wait_s
    handle = None
    while True:
        h = k32.CreateMutexW(None, True, name)
        err = ctypes.get_last_error()
        if h and err != 183:                     # ERROR_ALREADY_EXISTS
            handle = h
            break
        if h:
            k32.CloseHandle(h)
        if time.monotonic() >= deadline:
            break
        sleep(poll)
    try:
        yield handle is not None
    finally:
        if handle is not None:
            k32.ReleaseMutex(handle)
            k32.CloseHandle(handle)


class WakeTrainer:
    """The real training pieces (wake_train / wakeword); tests use a fake."""

    def __init__(self, cfg: dict, places: Places, report=lambda s: None):
        self.cfg, self.places, self.report = cfg, places, report

    def data(self):
        from .wake_train import training_data
        from .wakelearn import load_live
        pos, talk, others_train, others_test = training_data()
        return pos, talk, others_train, others_test, load_live()

    def calibrate(self, pos, talk, others_train, others_test, live, save_to: Path) -> dict:
        from . import wakeword
        from .wake_train import _stock_scorer
        stock, level = _stock_scorer(self.cfg)
        return wakeword.calibrate(pos, talk, others_train, others_test, stock, level,
                                  live=live, report=self.report, save_to=save_to)

    def candidate(self, pos, talk, others_train, live, result: dict, seed: int, path: Path,
                  kit: WakeKit) -> WakeKit:
        """A model trained like calibrate's final one, on this data only."""
        from . import wakeword
        neg = np.concatenate([wakeword.embed(wakeword.negative_windows(others_train)),
                              wakeword.embed(wakeword.negative_windows(talk)),
                              live["neg"].astype(np.float32)])
        model = wakeword.fit(pos, talk, noises=talk + others_train, seed=seed, per_clip=10,
                             neg_features=neg, pos_features=live["pos"])
        wakeword.save(model, result["threshold"], path, gate=np.float32(result["gate"]),
                      play_gate=np.float32(result["play_gate"]), positives=len(pos))
        return kit.with_model(path)


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    return len(a) == len(b) and np.array_equal(a, b)


def decide(fair: dict, result: dict, old: dict) -> tuple[bool, str]:
    """Keep the new model only if it beats the current one on his new lines (more caught
    and no more false fires, or as many caught and fewer false fires), and passes
    wake_train's held-out check."""
    from .wake_train import _acceptable
    cur, new = fair["current"], fair["new"]
    if not fair.get("lines"):
        return False, "no new lines to compare the two models on"
    numbers = (f"caught {new['caught']} vs {cur['caught']} of {fair['wake_lines']}, false "
               f"fires {new['fires']} vs {cur['fires']}")
    better = (new["caught"] > cur["caught"] and new["fires"] <= cur["fires"]) or \
             (new["caught"] >= cur["caught"] and new["fires"] < cur["fires"])
    if not better:
        return False, f"not better on your new lines ({numbers})"
    ok, why = _acceptable(result, old)
    if not ok:
        return False, why
    if "false_wakes_talk" in old and result.get("false_wakes_talk", 0) > old["false_wakes_talk"]:
        return False, "more false wakes on your own talk (held out)"
    return True, f"better on your new lines ({numbers})"


def retrain_wake(items: list[dict], kit, trainer, places: Places, folder: str,
                 wait_s: float = 3600.0, sleep=time.sleep) -> dict:
    """items: this batch's lines {"n", "clip", "cut" (None: no wake word), "pos" (path of
    the saved positive or None), "neg" (path of the saved talk or None)}."""
    from .testaudio import read_wav
    from .wakelearn import note_attempt
    with named_mutex(RETRAIN_MUTEX, wait_s=wait_s, sleep=sleep) as got:
        if not got:
            return {"done": False, "kept": False, "why": "another wake retrain was running"}
        pos, talk, others_train, others_test, live = trainer.data()
        if len(pos) < 10:
            return {"done": False, "kept": False,
                    "why": f"only {len(pos)} recordings of \"Hey Jarvis\""}
        mine_pos = {it["n"]: read_wav(it["pos"]) for it in items if it.get("pos")}
        mine_neg = {it["n"]: read_wav(it["neg"]) for it in items if it.get("neg")}
        rest_pos = [a for a in pos if not any(_same(a, b) for b in mine_pos.values())]
        rest_talk = [a for a in talk if not any(_same(a, b) for b in mine_neg.values())]
        target = places.model_file.with_name("wake_personal_phrase.npz")
        folds = [places.model_file.with_name(f"wake_personal_phrase_fold{k}.npz")
                 for k in (0, 1)]
        try:
            t0 = time.monotonic()
            result = trainer.calibrate(pos, talk, others_train, others_test, live, target)
            # The fair test: lines with a cut wake word or kept as talk, in two halves; a
            # model trained without one half against the current one, on that half.
            usable = [it for it in items if it.get("pos") or it.get("neg")]
            halves = [usable[0::2], usable[1::2]]
            fair = {"lines": len(usable),
                    "wake_lines": sum(1 for it in usable if it.get("pos")),
                    "current": {"caught": 0, "fires": 0}, "new": {"caught": 0, "fires": 0}}
            for k in (0, 1):
                train, test = halves[k], halves[1 - k]
                if not test:
                    continue
                cand = trainer.candidate(
                    rest_pos + [mine_pos[it["n"]] for it in train if it["n"] in mine_pos],
                    rest_talk + [mine_neg[it["n"]] for it in train if it["n"] in mine_neg],
                    others_train, live, result, k, folds[k], kit)
                for it in test:
                    cut = it["cut"] if it.get("pos") else None
                    for name, model in (("current", kit), ("new", cand)):
                        caught, fires = line_fires(model, it["clip"], cut)
                        fair[name]["caught"] += int(bool(caught))
                        fair[name]["fires"] += int(fires)
            return _settle(result, fair, target, places, folder, t0, note_attempt)
        finally:                         # never leave half-made models next to his
            target.unlink(missing_ok=True)
            for f in folds:
                f.unlink(missing_ok=True)


def _settle(result: dict, fair: dict, target: Path, places: Places, folder: str, t0: float,
            note_attempt) -> dict:
    """Keep the new model or not (decide), back up the current one first, note it."""
    old = pt.read_json(places.wake_report)
    keep, why = decide(fair, result, old)
    result.update(fair_test=fair, phrase_batch=folder, kept=keep, why=why,
                  seconds=round(time.monotonic() - t0),
                  when=time.strftime("%Y-%m-%d %H:%M"), automatic=True)
    if keep:
        backup = places.wake_out / f"backup_wake_personal_phrase_{folder}.npz"
        if places.model_file.exists() and not backup.exists():
            places.wake_out.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(places.model_file.read_bytes())
        os.replace(target, places.model_file)
        places.wake_report.parent.mkdir(parents=True, exist_ok=True)
        places.wake_report.write_text(json.dumps(result, indent=2), encoding="utf-8")
        result["backup"] = backup.name
    try:
        note_attempt(result=result)
    except Exception:
        log.debug("couldn't note the wake retrain", exc_info=True)
    log.info("phrase training %s: wake retrain %s (%s)", folder,
             "kept" if keep else "not used", why)
    return {"done": True, **result}


# ---- names ------------------------------------------------------------------------------------------


def add_names(lines: list[Line], memory_path: Path | None = None, running: bool = False,
              app_terms=None) -> dict:
    """The lines' names into memory.names (memory.add_name): no duplicates, the fixed app
    names left out (Scribe always has those), nothing old pushed out: what doesn't fit in
    memory.MAX_NAMES is reported instead. Not while Jarvis runs (it would write its own
    copy of memory.json over the change)."""
    from .memory import MAX_NAMES, Memory
    app = {t.lower() for t in (app_terms if app_terms is not None
                               else DEFAULTS["stt"]["cloud_app_terms"])}
    wanted, seen = [], set()
    for ln in lines:
        for name, kind in ln.names:
            if name.lower() not in app and name.lower() not in seen:
                wanted.append((name, kind))
                seen.add(name.lower())
    out = {"before": [], "added": [], "not_added": [], "note": ""}
    if running:
        out.update(not_added=[n for n, _ in wanted], note="Jarvis was running, so the names "
                   "weren't added to its memory.")
        return out
    mem = Memory(memory_path or DATA_DIR / "memory.json")
    if mem.problem:
        out.update(not_added=[n for n, _ in wanted], note="memory.json had a problem, so the "
                   "names weren't added: " + mem.problem)
        return out
    out["before"] = mem.known_names()
    have = {n.lower() for n in out["before"]}
    new = [(n, k) for n, k in wanted if n.lower() not in have]
    room = max(0, MAX_NAMES - len(out["before"]))
    for name, kind in new[:room]:
        mem.add_name(name, kind)
    if new[:room] and not mem.save():
        out.update(not_added=[n for n, _ in new], note="couldn't save memory.json")
        return out
    out["added"] = [n for n, _ in new[:room]]
    out["not_added"] = [n for n, _ in new[room:]]
    left = MAX_NAMES - len(mem.known_names())
    if out["not_added"]:
        out["note"] = (f"Jarvis's names list is full ({MAX_NAMES}), so these weren't added "
                       f"(no older ones were removed): {', '.join(out['not_added'])}.")
    elif left < 5:
        out["note"] = f"Jarvis's names list is nearly full ({MAX_NAMES - left} of {MAX_NAMES})."
    return out


# ---- one batch ------------------------------------------------------------------------------------


def _wer(rows: list[dict], key: str) -> dict:
    scored = [r[key] for r in rows if isinstance(r.get(key), dict) and "wrong" in r[key]
              and r.get("quality") == "ok"]
    wrong = sum(x["wrong"] for x in scored)
    words = sum(x["words"] for x in scored)
    return {"ran": bool(scored), "wer": round(wrong / words, 4) if words else None,
            "wrong": wrong, "words": words, "lines": len(scored),
            "exact": sum(1 for x in scored if x["wrong"] == 0),
            "lines_wrong": [r["n"] for r in rows if isinstance(r.get(key), dict)
                            and r[key].get("wrong", 0) > 0]}


def _main_key(row: dict) -> str | None:
    for key in ("scribe_after", "whisper"):
        if isinstance(row.get(key), dict) and "heard" in row[key]:
            return key
    return None


def learn_batch(folder: Path, cfg: dict, places: Places, whisper=None, scribe=None,
                kit=None, trainer=None, improve=None, jarvis_running=lambda: False,
                progress=lambda s: None, retrain_wait_s: float = 3600.0) -> dict:
    """Everything above for one batch folder. whisper: audio -> text (or None / a str:
    why not); scribe: a scribe.Scribe (or None); kit: WakeKit; trainer: WakeTrainer (or
    None: no retrain); improve: folder -> dict (the Whisper fine-tune) or None."""
    from .testaudio import read_wav, write_wav
    rows = pt.read_jsonl(folder / "index.jsonl")
    meta = pt.read_json(folder / "batch.json")
    batch_no = int(meta.get("batch") or (rows[0].get("batch") if rows else 0) or 0)
    lines = {int(r["n"]): line_from_row(r) for r in rows}
    clips = {}
    for r in rows:
        try:
            clips[int(r["n"])] = read_wav(folder / f"{int(r['n']):02d}.wav")
        except Exception:
            log.warning("phrase training: can't read %s/%02d.wav", folder.name, int(r["n"]))
    out_rows = [{"n": int(r["n"]), "id": r.get("id"), "text": r.get("text", ""),
                 "variant": r.get("variant", 0), "cat": r.get("cat"),
                 "quality": r.get("quality", "ok")} for r in rows if int(r["n"]) in clips]
    report = {"batch": batch_no, "folder": folder.name,
              "when": time.strftime("%Y-%m-%d %H:%M:%S"), "lines_recorded": len(rows)}

    # Names (the recorder normally added them already, while Jarvis was off).
    if "names_added" not in meta:
        names = add_names(list(lines.values()), places.memory, running=jarvis_running())
        meta.update(names_before=names["before"], names_added=names["added"],
                    names_not_added=names["not_added"], names_note=names["note"])
        pt.write_meta(folder, meta)
    before = list(meta.get("names_before", []))
    after = before + [n for n in meta.get("names_added", []) if n not in before]

    # Hearings.
    progress("Whisper")
    if callable(whisper):
        report["whisper_why"] = ""
        try:
            for r in out_rows:
                try:
                    r["whisper"] = {"heard": whisper(clips[r["n"]])}
                except WhisperUnavailable as e:
                    report["whisper_why"] = str(e)
                    break
                except Exception as e:
                    r["whisper"] = {"error": f"{type(e).__name__}: {e}"[:200]}
        finally:
            if hasattr(whisper, "close"):        # off the graphics card until next time
                whisper.close()
        report["whisper_model"] = getattr(whisper, "model_name", None)
        if getattr(whisper, "waited_s", 0):
            report["whisper_waited_for_game_s"] = round(whisper.waited_s)
    else:
        report["whisper_why"] = whisper or "off"
    progress("Scribe")
    report["scribe_seconds"] = 0.0
    if scribe is not None:
        def hear(job):
            r, key, names = job
            try:
                text, mode = scribe_hear(scribe, clips[r["n"]], names)
                return r, key, {"heard": text, "mode": mode}
            except Exception as e:
                return r, key, {"error": str(e)[:200]}
        jobs = [(r, key, names) for r in out_rows
                for key, names in (("scribe_before", before), ("scribe_after", after))]
        with ThreadPoolExecutor(max_workers=2) as pool:
            for r, key, value in pool.map(hear, jobs):
                r[key] = value
                if "heard" in value:
                    report["scribe_seconds"] += len(clips[r["n"]]) / RATE
        report["scribe_seconds"] = round(report["scribe_seconds"], 1)
        report["scribe_why"] = ""
    else:
        report["scribe_why"] = "off"

    # Scores per line.
    for r in out_rows:
        line = lines[r["n"]]
        for key in ("whisper", "scribe_before", "scribe_after"):
            h = r.get(key)
            if isinstance(h, dict) and "heard" in h:
                h["wrong"], h["words"] = word_errors(r["text"], h["heard"])
                h["names_missed"] = names_missed(line.names, h["heard"])
                fixed = fixed_phrase_ok(line, h["heard"])
                if fixed is not None:
                    h["fixed_phrase_ok"] = fixed

    # The wake word.
    progress("wake word")
    items = []
    wake_info = {"lines": 0, "caught": 0, "missed": [], "positives": 0, "talk": 0,
                 "stop_saved": 0, "not_used": []}
    if kit is not None:
        from .commands import says_stop
        for r in out_rows:
            line, clip = lines[r["n"]], clips[r["n"]]
            item = {"n": r["n"], "clip": clip, "cut": None, "pos": None, "neg": None}
            hearings = [r[k]["heard"] for k in ("whisper", "scribe_before", "scribe_after")
                        if isinstance(r.get(k), dict) and "heard" in r[k]]
            good = r["quality"] == "ok"
            stopish = line.kind == "stop" or says_stop(r["text"])
            name = f"phrase_{folder.name}_{r['n']:02d}.wav"
            w = {}
            if line.wake:
                w = find_wake(kit, clip)
                wake_info["lines"] += good
                if good and w["caught"]:
                    wake_info["caught"] += 1
                elif good:
                    wake_info["missed"].append(r["n"])
                if good and w["located"]:
                    item["cut"] = w["cut"]
                    places.wake_out.mkdir(parents=True, exist_ok=True)
                    item["pos"] = places.wake_out / f"pos_{name}"
                    write_wav(item["pos"], clip[:w["cut"]])
                    wake_info["positives"] += 1
                    tail = clip[w["cut"] + int(0.08 * RATE):]
                    why = _talk_problem(kit, tail, hearings, 1, stopish, r, line)
                    if why is None:
                        item["neg"] = places.wake_out / f"neg_{name}"
                        write_wav(item["neg"], tail)
                        wake_info["talk"] += 1
                    else:
                        w["talk_why"] = why
                elif good:
                    wake_info["not_used"].append({"n": r["n"], "why": w["why"]})
            elif good and line.kind == "stop":
                if not hearings or any(says_stop(h) for h in hearings):
                    places.stop_out.mkdir(parents=True, exist_ok=True)
                    write_wav(places.stop_out / f"pos_{name}", clip)
                    wake_info["stop_saved"] += 1
            elif good:
                why = _talk_problem(kit, clip, hearings, 0, stopish, r, line)
                if why is None:
                    places.wake_out.mkdir(parents=True, exist_ok=True)
                    item["neg"] = places.wake_out / f"neg_{name}"
                    write_wav(item["neg"], clip)
                    wake_info["talk"] += 1
                else:
                    w["talk_why"] = why
            r["wake"] = {k: v for k, v in w.items() if k != "head_ok"}
            items.append(item)
    else:
        wake_info["why"] = "off"
    report["wake"] = wake_info

    # Failed lines (they come back in a later batch) and the totals.
    for r in out_rows:
        line = lines[r["n"]]
        key = _main_key(r)
        why, sev = [], 0.0
        if key:
            main = r[key]
            if main["wrong"]:
                why.append(f"{key} {main['wrong']} words wrong")
                sev += 2.0 * main["wrong"] / max(1, main["words"])
            if main["names_missed"]:
                why.append(f"{key} missed {', '.join(main['names_missed'])}")
                sev += len(main["names_missed"])
            if main.get("fixed_phrase_ok") is False:
                why.append(f"{key}'s hearing doesn't work as the fixed phrase")
                sev += 1.0
        wh = r.get("whisper")
        if key != "whisper" and isinstance(wh, dict) and wh.get("wrong"):
            why.append(f"whisper {wh['wrong']} words wrong")
            sev += 0.5 * wh["wrong"] / max(1, wh["words"])
        if line.wake and r["quality"] == "ok" and isinstance(r.get("wake"), dict) and \
                r["wake"] and not r["wake"].get("caught"):
            why.append("wake word missed")
            sev += 1.0
        r["failed"], r["severity"], r["why_failed"] = bool(why), round(sev, 3), why
    report["whisper"] = _wer(out_rows, "whisper")
    report["scribe_before"] = _wer(out_rows, "scribe_before")
    report["scribe_after"] = _wer(out_rows, "scribe_after")
    main_key = "scribe_after" if report["scribe_after"]["ran"] else "whisper"
    failing = sorted({n for r in out_rows if isinstance(r.get(main_key), dict)
                      for n in r[main_key].get("names_missed", [])})
    report["names"] = {"added": meta.get("names_added", []),
                       "not_added": meta.get("names_not_added", []),
                       "note": meta.get("names_note", ""), "still_failing": failing}
    report["lines"] = out_rows
    _write_report(folder, report)

    # The retrain (holds wake_train's mutex), then the Whisper fine-tune.
    if trainer is not None and kit is not None and items:
        progress("wake retrain")
        try:
            report["wake"]["retrain"] = retrain_wake(items, kit, trainer, places, folder.name,
                                                     wait_s=retrain_wait_s)
        except Exception as e:
            log.exception("phrase training: wake retrain failed")
            report["wake"]["retrain"] = {"done": False, "kept": False,
                                         "why": f"failed: {type(e).__name__}: {e}"[:200]}
    else:
        report["wake"]["retrain"] = {"done": False, "kept": False, "why": "off"}
    _write_report(folder, report)
    history_row = _history_row(report)
    pt._append(places.out / "history.jsonl", history_row)
    write_summary(places.out, report, summary_line(report, _previous(places.out, batch_no)))
    if improve is not None:
        progress("Whisper fine-tune")
        report["whisper_improve"] = improve(folder)
        _write_report(folder, report)
        line = report["whisper_improve"].get("line") if report["whisper_improve"].get("ran") \
            else ""
        if line:
            add_to_summary(places.out, "Whisper training: " + line.removeprefix("Whisper: "))
    return report


def _talk_problem(kit, audio: np.ndarray, hearings: list[str], wakes: int, stopish: bool,
                  row: dict, line: Line) -> str | None:
    """Why this audio can't be kept as his ordinary talk ("not Hey Jarvis"), or None.
    The words must be known (a hearing), have no "Jarvis" beyond the wakes the line
    starts with, roughly match the line, the stock model must stay quiet, and it must
    not be the stop word (its training reads this talk as "not terminate")."""
    if stopish:
        return "the stop word"
    if not hearings:
        return "no hearing to check the words"
    if any(jarvis_words(h) > wakes for h in hearings):
        return "a hearing has \"Jarvis\" in it"
    if pt.speech_span(audio)[1] - pt.speech_span(audio)[0] < int(0.4 * RATE):
        return "too short"
    key = _main_key(row)
    if key and row[key]["words"] and row[key]["wrong"] / row[key]["words"] > 0.5:
        return "the hearing doesn't match the line"
    _, s, _, _ = scan_line(kit, audio)
    if s.max(initial=0) >= STOCK_QUIET:
        return "the stock wake model reacted"
    return None


def _write_report(folder: Path, report: dict) -> None:
    tmp = folder / "report.json.tmp"
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str),
                   encoding="utf-8")
    os.replace(tmp, folder / "report.json")


def _history_row(report: dict) -> dict:
    rt = report["wake"].get("retrain") or {}
    return {"batch": report["batch"], "folder": report["folder"], "when": report["when"],
            "lines": len(report["lines"]), "whisper_wer": report["whisper"]["wer"],
            "whisper_model": report.get("whisper_model"),
            "scribe_wer_before": report["scribe_before"]["wer"],
            "scribe_wer_after": report["scribe_after"]["wer"],
            "wake_caught": report["wake"]["caught"], "wake_lines": report["wake"]["lines"],
            "wake_model": "kept" if rt.get("kept") else ("unchanged" if rt.get("done")
                                                         else "skipped"),
            "wake_why": rt.get("why", ""),
            "names_failing": report["names"]["still_failing"],
            "failed_ids": [r["id"] for r in report["lines"] if r.get("failed")]}


def load_progress(out: Path | None = None) -> list[dict]:
    """The running history: the last row per batch folder, by batch number."""
    rows = {}
    for r in pt.read_jsonl((out or pt.OUT) / "history.jsonl"):
        rows[r.get("folder")] = r
    return sorted(rows.values(), key=lambda r: (r.get("batch", 0), r.get("folder", "")))


def _previous(out: Path, batch_no: int) -> dict | None:
    rows = [r for r in load_progress(out) if r.get("batch", 0) < batch_no]
    return rows[-1] if rows else None


def _pct(x) -> str:
    return f"{round(100 * x)}%"


def summary_line(report: dict, prev: dict | None) -> str:
    """"Batch 3: Whisper 22% -> 19% words wrong, Scribe 9% -> 8%, wake 37/38. ..." (the
    arrows compare with the batch before; batch 1's Scribe arrow is before -> after his
    names)."""
    parts = []
    w = report["whisper"]["wer"]
    if w is not None:
        pw = (prev or {}).get("whisper_wer")
        before, now = (prev or {}).get("whisper_model"), report.get("whisper_model")
        if pw is not None and before and now and before != now:
            parts.append(f"Whisper {_pct(w)} words wrong (new model, {now})")
        elif pw is not None:
            parts.append(f"Whisper {_pct(pw)} -> {_pct(w)} words wrong")
        else:
            parts.append(f"Whisper {_pct(w)} words wrong")
    sa, sb = report["scribe_after"]["wer"], report["scribe_before"]["wer"]
    if sa is not None:
        ps = (prev or {}).get("scribe_wer_after")
        if ps is not None:
            parts.append(f"Scribe {_pct(ps)} -> {_pct(sa)}")
        elif sb is not None:
            parts.append(f"Scribe {_pct(sb)} -> {_pct(sa)} with your names")
        else:
            parts.append(f"Scribe {_pct(sa)}")
    wk = report["wake"]
    if wk.get("lines"):
        parts.append(f"wake {wk['caught']}/{wk['lines']}")
    text = f"Batch {report['batch']}: " + (", ".join(parts) if parts else "recorded") + "."
    rt = wk.get("retrain") or {}
    if rt.get("kept"):
        text += " New wake model in use."
    elif rt.get("done"):
        text += " Wake model unchanged (the new one wasn't better)."
    if report["names"].get("not_added"):
        text += " Names list full."
    return text


def write_summary(out: Path, report: dict, text: str) -> None:
    data = {"batch": report["batch"], "folder": report["folder"], "text": text,
            "when": time.strftime("%Y-%m-%d %H:%M:%S"), "shown": False,
            "report": f"{report['folder']}/report.json"}
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / (SUMMARY + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out / SUMMARY)


def add_to_summary(out: Path, extra: str) -> None:
    """A later result (the Whisper fine-tune): added to the summary if it hasn't been
    shown yet, else a new summary of its own."""
    data = pt.read_json(out / SUMMARY)
    if data and not data.get("shown"):
        data["text"] = f"{data.get('text', '')} {extra}".strip()
    else:
        data = {**data, "text": extra, "shown": False}
    data["when"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = out / (SUMMARY + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out / SUMMARY)


def take_summary(out: Path | None = None) -> str | None:
    """For Jarvis: the last phrase-training result if it hasn't been shown, marked shown.
    Never raises."""
    out = out or pt.OUT
    try:
        data = pt.read_json(out / SUMMARY)
        if not data or data.get("shown") or not data.get("text"):
            return None
        data["shown"] = True
        tmp = out / (SUMMARY + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, out / SUMMARY)
        return str(data["text"])
    except Exception:
        log.debug("phrase training: couldn't read the summary", exc_info=True)
        return None


def _end_tree(proc) -> None:
    """Stop a process and what it started (a training run has workers)."""
    if isinstance(proc, subprocess.Popen) and proc.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_whisper_improve(folder: Path, command: list[str] | None = None, games=None,
                        popen=subprocess.Popen, sleep=time.sleep, clock=time.monotonic,
                        poll_s: float = GAME_CHECK_S, limit_s: float = GAME_WAIT_S,
                        timeout_s: float = WHISPER_IMPROVE_TIMEOUT) -> dict:
    """The Whisper fine-tune on this batch, at low priority, if its venv is there. Never
    while a GPU game runs (a design rule): it waits for the game to end (at most limit_s in
    all), and a game that starts while it trains stops it; it starts again when the game
    ends. Its output goes to <batch>/whisper_improve.log; the last line is the result."""
    cmd = [a.replace("{folder}", str(folder.resolve())) for a in (command or WHISPER_IMPROVE)]
    if not Path(cmd[0]).exists():
        return {"ran": False, "why": "the Whisper training venv isn't there yet"}
    if len(cmd) > 1 and cmd[1].endswith(".py") and not Path(cmd[1]).exists():
        return {"ran": False, "why": f"{Path(cmd[1]).name} isn't there yet"}
    games = games if games is not None else _games()
    out_path = folder / "whisper_improve.log"
    waited, stops = 0.0, 0
    while True:
        ok, w, game = wait_no_game(games, max(0.0, limit_s - waited), poll_s, sleep, clock)
        waited += w
        info = {"waited_for_game_s": round(waited), "stopped_for_games": stops}
        if not ok:
            return {"ran": False, **info, "why": f"{game} kept the graphics card for "
                    f"{round(limit_s / 3600, 1):g} h, so it didn't run"}
        try:
            with open(out_path, "w", encoding="utf-8") as out:
                proc = popen(cmd, cwd=str(ROOT), stdout=out, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW | 0x00004000)
                t0, stopped = clock(), False
                while proc.poll() is None:
                    if clock() - t0 > timeout_s:
                        _end_tree(proc)
                        return {"ran": True, "code": None, "line": "", **info,
                                "why": f"stopped after {round(timeout_s / 3600, 1):g} h"}
                    sleep(poll_s)
                    if proc.poll() is None and game_running(games):
                        _end_tree(proc)
                        stops, stopped = stops + 1, True
                        log.info("phrase training: a game started; the Whisper fine-tune "
                                 "stopped until it ends")
                        break
        except OSError as e:
            return {"ran": False, **info, "why": f"couldn't start it ({e})"}
        if stopped:
            continue
        try:
            text = out_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return {"ran": True, "code": proc.returncode, "line": (lines[-1] if lines else "")[:300],
                "waited_for_game_s": round(waited), "stopped_for_games": stops}


# ---- the bench (scripts/bench_brain.py) ---------------------------------------------------------


def _strip_wake(text: str) -> str:
    try:
        from .listener import after_wake
        rest, found = after_wake(text)
        return rest if found else text
    except Exception:
        return command_text(text)


def _case(line: Line, text: str, alt: str | None = None) -> tuple:
    e = line.expect
    checks = e.get("checks") or []
    check = (lambda a, c=checks: check_args(a, c)) if checks else None
    opts = {}
    if e.get("pending"):
        opts["pending"] = tuple(e["pending"])
    if e.get("last"):
        opts["last"] = tuple(e["last"])
    if alt:
        opts["alt"] = alt
    return (text, set(e.get("tools") or ()), e.get("ctx"), check, opts)


def bench_cases(kind: str = "clean", out: Path | None = None) -> list[tuple]:
    """Cases in bench_brain's shape (text, tools, context key, check, options) for the
    lines the brain decides. "clean": batch 1 and every line recorded so far, as written
    (grows batch by batch); "heard": every learnt line as Scribe (else Whisper) heard it,
    with Whisper's hearing as the second one."""
    history = pt.load_history(out)
    cases = []
    if kind == "clean":
        seen = set()
        pairs = [(ln, ln.text) for ln in BATCH_1]
        pairs += [(line_from_row(r), r.get("text", "")) for b in history for r in b["rows"]]
        for ln, text in pairs:
            if (ln.id, text) in seen or ln.expect.get("via", "brain") != "brain":
                continue
            seen.add((ln.id, text))
            cases.append(_case(ln, command_text(text)))
        return cases
    for b in history:
        by_n = {int(r["n"]): line_from_row(r) for r in b["rows"]}
        for r in b["report"].get("lines", []):
            ln = by_n.get(int(r.get("n", -1)))
            if ln is None or ln.expect.get("via", "brain") != "brain":
                continue
            key = _main_key(r)
            if not key or not r[key].get("heard"):
                continue
            alt = r["whisper"].get("heard") if key != "whisper" and isinstance(
                r.get("whisper"), dict) else None
            cases.append(_case(ln, _strip_wake(r[key]["heard"]),
                               _strip_wake(alt) if alt else None))
    return cases


# ---- the background process --------------------------------------------------------------------


def unlearned(out: Path | None = None) -> list[Path]:
    return [b["dir"] for b in pt.load_history(out) if not b["report"]]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--learn", action="store_true", help="learn from the saved batches")
    ap.add_argument("--batch", help="this batch folder (also if it was learnt before)")
    ap.add_argument("--no-scribe", action="store_true")
    ap.add_argument("--no-whisper", action="store_true")
    ap.add_argument("--no-wake", action="store_true", help="no wake cut or retrain")
    ap.add_argument("--no-retrain", action="store_true")
    ap.add_argument("--no-improve", action="store_true", help="skip the Whisper fine-tune")
    args = ap.parse_args()
    if not args.learn:
        ap.print_help()
        return
    from .app import JARVIS_MUTEX, _is_running, _setup_logging
    _setup_logging()
    cfg = load_config()
    places = Places.default()
    with named_mutex(LEARN_MUTEX, wait_s=5 * 3600, poll=30) as got:
        if not got:
            log.warning("phrase training: another learning run kept going for 5 h; giving up")
            return
        todo = unlearned(places.out)
        if args.batch:
            todo = [d for d in todo if d.name != args.batch] + [places.out / args.batch]
        todo = [d for d in todo if (d / "index.jsonl").exists()]
        if not todo:
            log.info("phrase training: nothing to learn")
            return
        scribe = None
        if not args.no_scribe:
            try:
                from . import scribe as scribe_mod
                from . import spend
                spend.enable(cfg.get("spend"))
                sc = scribe_mod.Scribe(cfg["stt"])
                scribe = sc if sc.has_key else None
            except Exception:
                log.exception("phrase training: Scribe isn't available")
        kit = trainer = None
        if not args.no_wake:
            try:
                kit = WakeKit(cfg)
                trainer = None if args.no_retrain else WakeTrainer(
                    cfg, places, report=lambda s: log.info("phrase training: %s", s))
            except Exception:
                log.exception("phrase training: the wake models didn't load")
        improve = None if args.no_improve else run_whisper_improve
        # Started for the Whisper part of each batch only, never while a game runs.
        hear = "off" if args.no_whisper else LocalWhisper(cfg)
        try:
            reports = []
            for d in todo:
                try:
                    from . import spend
                    spend.set_command(f"phrase_train {d.name}")
                except Exception:
                    pass
                log.info("phrase training: learning from %s", d.name)
                reports.append((d, learn_batch(
                    d, cfg, places, whisper=hear, scribe=scribe, kit=kit, trainer=trainer,
                    improve=None, jarvis_running=lambda: _is_running(JARVIS_MUTEX),
                    progress=lambda s, n=d.name: log.info("phrase training %s: %s", n, s))))
        finally:
            if isinstance(hear, LocalWhisper):
                hear.close()
        if improve is not None:                  # GPU free of our whisper-server by now
            for d, report in reports:
                report["whisper_improve"] = improve(d)
                _write_report(d, report)
                line = report["whisper_improve"].get("line", "")
                if report["whisper_improve"].get("ran") and line:
                    add_to_summary(places.out, "Whisper training: " + line.removeprefix("Whisper: "))
                log.info("phrase training %s: Whisper fine-tune %s", d.name,
                         report["whisper_improve"])


if __name__ == "__main__":
    main()
