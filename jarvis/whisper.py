"""Whisper on the GPU: the local speech-to-text for commands.

Since 2026-11-18 02:46 (owner: "Large-v3, Hindi on demand"; he wasn't sure about turbo's
accuracy, 37% vs 29% words wrong): large-v3 for the English pass, always loaded (~2.0
GB), and turbo for the Hindi pass in a second server loaded only when the Hindi line can
matter (Scribe failed or late, ElevenLabs paused for credit) and unloaded 2.5 s after its
last use. `setup = "one"` (02:00-02:46) = one turbo server for both passes.

No graphics card while he plays (design note, a hard rule: CS2, Fortnite,
FIFA... must keep their FPS): when jarvis.games says a GPU game runs, the server is
stopped (its memory freed) and `ready` is False, so no command waits on it: Scribe live
hears, Parakeet (CPU) is the second hearing and the fallback. It starts again when the
game ends (~1.3 s for turbo). No games module = no game.

Why (2026-11-17): on the owner's commands through the webcam mic, Parakeet got 52% of
the words wrong, Whisper turbo 26% ("Open WhatsApp" vs "Hope it works."), at ~70 ms per
command on the RTX 4070 Ti. Parakeet stays as the second hearing (it's better on some
ordinary sentences) and the fallback if Whisper isn't running.

Runs whisper.cpp's server (official CUDA 12.4 build, runtime/whisper-cuda12) as a child
process tied to Jarvis's lifetime, model loaded once on the GPU (~0.6 GB). No word list
in the prompt: with one, unclear audio came back as the list itself ("Kesariya, lofi,
music, one, Sporting, play."), which could start things nobody asked for.
"""
from __future__ import annotations

import io
import logging
import re
import secrets
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import requests

from .config import ROOT

log = logging.getLogger("jarvis")
# What Whisper says on silence or unclear sound (it was trained on subtitles). Compared
# without punctuation: "Thank you, sir." == "thank you sir".
_STOCK = (r"(?:thank you(?: very much| so much| sir| all| everyone)?|thanks(?: for watching)?|"
          r"bye|you|please subscribe|okay|ok|hmm+|uh+|um+)")
# One stock phrase or several in a row ("Thank you. Thank you."), or a subtitle credit.
HALLUCINATIONS = re.compile(rf"^(?:{_STOCK}(?: {_STOCK})*|subtitles by.*)$")
# Sound tags instead of words: whisper.cpp's "[BLANK_AUDIO]" for silence, "[Music]",
# "(upbeat music)", "*laughs*", music notes (a turned-down video). Plausible, not seen
# live yet (stress test 2026-11-18): they passed as words, beat Parakeet's real hearing,
# and a sure wake followed by silence no longer counted as "said nothing" (a design rule).
_TAGS = re.compile(r"\[[^\]]{0,80}\]|\([^)]{0,80}\)|\*[^*]{0,80}\*|[♪♫♩♬]")


def looks_made_up(text: str) -> bool:
    """Whisper's inventions on silence or unclear sound: nothing but stock phrases,
    sound tags, or both."""
    plain = " ".join(re.sub(r"[^\w\s]", " ", _TAGS.sub(" ", text.lower())).split())
    return not plain or bool(HALLUCINATIONS.match(plain))


def _wav(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def _games():
    """jarvis.games (another helper's module), or None if it's missing or broken: then
    there is never a game."""
    try:
        from . import games
        return games
    except Exception:
        return None


def game_now(games=None) -> str | None:
    """The GPU-heavy game running now, else None. Any error counts as no game."""
    games = games if games is not None else _games()
    if games is None:
        return None
    try:
        if hasattr(games, "gpu_game"):
            name = games.gpu_game()
        else:
            name = "a game" if games.is_gaming() else None
        return str(name) if name else None
    except Exception:
        log.debug("couldn't tell whether a game runs", exc_info=True)
        return None


RETRY_S = 30.0             # first pause before a server that failed or died is started again
RETRY_MAX_S = 600.0        # it doubles with each failure up to this
STEADY_S = 600.0           # up this long = it works: the next pause is RETRY_S again


class WhisperOff(RuntimeError):
    """The server is stopped on purpose (a game has the graphics card, or Jarvis stops)."""


class Whisper:
    """setup "two" (default; design note: "Large-v3, Hindi on demand"): the
    English pass on `large_model` (large-v3) on `port`, always loaded; the Hindi pass on
    `hindi_model` (turbo) in a second server on `hindi_port`. With `hindi_on_demand`
    (default) that one is loaded only when the Hindi line can matter (want_hindi: Scribe
    failed or late; kept loaded while ElevenLabs is paused for credit) and unloaded
    `hindi_idle_s` after its last use. Without it, both run all the time (the 23:35
    setup; if the Hindi one fails to start, the main one does it).
    setup "one" (02:00-02:46): one server with `model` (turbo) for both passes; `shared`
    is True and the listener runs them in turn, English first.
    Never on the graphics card while a GPU game runs (a design rule): both servers stop."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.url = f"http://127.0.0.1:{int(cfg.get('port', 8766))}"
        self.hindi_url = None
        # The servers answer only under this path. whisper-server has no key and lets every origin
        # in, so any web page in his browser could reach /inference and /load (25 Dec 2026).
        # Never log it.
        self._secret = "/" + secrets.token_hex(32)
        self.proc: subprocess.Popen | None = None
        self.hindi_proc: subprocess.Popen | None = None
        self.ready = False
        self.gaming: str | None = None       # the game that has the graphics card now
        self.restart_s: float | None = None  # how long the last start after a game took
        self.hindi_load_s: float | None = None   # how long the last Hindi load took
        self._off = ""                       # why it's stopped on purpose ("" = it isn't)
        self._wait_s = 30.0
        self._games = None
        self._pause = RETRY_S                # the next pause before starting it again
        self._up_at = 0.0                    # when it last came up (monotonic)
        self._watcher: threading.Thread | None = None
        self._watch_stop = threading.Event()
        self._hi_lock = threading.Lock()
        self._hi_loading: threading.Event | None = None   # set when a load ends
        self._hi_last = 0.0                  # its last use (monotonic)
        self._hi_busy = 0                    # Hindi requests in flight
        self.hold_hindi = False              # control mode is on: keep it loaded

    def _path(self, key: str) -> Path:
        p = Path(self.cfg[key])
        return p if p.is_absolute() else ROOT / p

    def _launch(self, model: Path, port: int) -> subprocess.Popen:
        args = [str(self._path("exe")), "-m", str(model), "--host", "127.0.0.1",
                "--port", str(port), "-l", "en", "-nt", "-t", "4"]
        log.info("starting whisper-server: %s", " ".join(args))
        proc = subprocess.Popen(args + ["--request-path", self._secret],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            from .brain import _kill_with_parent        # "shut down" ends it too (a design rule)
            _kill_with_parent(proc)
        except Exception:
            log.exception("couldn't tie whisper-server to Jarvis's lifetime")
        return proc

    def _wait_up(self, proc: subprocess.Popen, url: str, wait_s: float) -> bool:
        deadline = time.monotonic() + wait_s
        silence = np.zeros(8000, np.float32)
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False
            if self._games is not None and game_now(self._games):
                return False                     # a game began meanwhile (a design rule)
            try:
                self._post(url, silence, None, 5.0)    # loads it on the GPU
                return True
            except requests.RequestException as e:
                if getattr(e.response, "status_code", None) == 404:
                    log.warning("whisper: another whisper-server already answers at %s (left over "
                                "from an earlier start?); end it first", url)
                    return False
                time.sleep(0.3)
        return False

    @property
    def two(self) -> bool:
        return str(self.cfg.get("setup", "two")).strip().lower() == "two"

    @property
    def hindi_on_demand(self) -> bool:
        """The Hindi server only when needed (setup "two", the default)."""
        return (self.two and bool(self.cfg.get("hindi_on_demand", True))
                and bool(self.cfg.get("hindi", True)) and bool(self.cfg.get("hindi_model")))

    @property
    def shared(self) -> bool:
        """Both passes on one server: they queue there, so run them in turn."""
        return not self.hindi_on_demand and self.hindi_url is None and self.hindi_proc is None

    @property
    def hindi_ready(self) -> bool:
        return self.hindi_url is not None

    def _model(self) -> Path:
        return (self._path("large_model") if self.two and self.cfg.get("large_model")
                else self._path("model"))

    def start(self, wait_s: float = 30.0, keep_trying: bool = False) -> None:
        """Starts the English server (and, without hindi_on_demand, the Hindi one), or,
        while a GPU game runs, leaves them off (ready False) until it ends. Then keeps
        watch: games every `game_check_s`, the on-demand Hindi server every 0.25 s.
        keep_trying: a start that fails doesn't raise; the watch tries again (20 Dec 2026:
        it failed once at sign-in and stayed off for 12.5 hours without a word)."""
        exe, model = self._path("exe"), self._model()
        if not exe.exists() or not model.exists():
            raise RuntimeError(f"Whisper isn't installed ({exe.name} / {model.name})")
        self._wait_s = wait_s
        self._games = _games() if self.cfg.get("game_pause", True) else None
        game = game_now(self._games) if self._games is not None else None
        if game:
            self.gaming, self._off = game, f"{game} has the graphics card"
            log.info("whisper: not started: %s is running (no graphics card while he plays); "
                     "it starts when the game ends", game)
        else:
            try:
                self._up(wait_s)
            except Exception as e:
                if not keep_trying:
                    raise
                self._off = "it didn't start"
                log.warning("whisper: it didn't start (%s: %s); Parakeet hears meanwhile, "
                            "trying again in %.0f s", type(e).__name__, e, self._pause)
        if (keep_trying or self._games is not None or self.hindi_on_demand) and \
                self._watcher is None:
            self._watcher = threading.Thread(target=self._upkeep, daemon=True,
                                             name="whisper-upkeep")
            self._watcher.start()

    def _up(self, wait_s: float) -> None:
        if self.proc is not None or self.hindi_proc is not None:
            self._down("starting again")         # never two servers at once
        model = self._model()
        self.proc = self._launch(model, int(self.url.rsplit(":", 1)[1]))
        hindi = self.cfg.get("hindi_model")
        if (self.two and not self.hindi_on_demand and hindi and self.cfg.get("hindi", True)
                and self._path("hindi_model").exists()
                and self._path("hindi_model") != model):
            port = int(self.cfg.get("hindi_port", 8767))
            self.hindi_proc = self._launch(self._path("hindi_model"), port)
            hindi_url = f"http://127.0.0.1:{port}"
        else:
            hindi_url = None
        if self.proc.poll() is not None or not self._wait_up(self.proc, self.url, wait_s):
            self._down("didn't come up")
            raise RuntimeError("whisper-server didn't come up")
        self._off = ""
        self._up_at = time.monotonic()
        self.ready = True
        if self.hindi_proc is not None:
            if self._wait_up(self.hindi_proc, hindi_url, wait_s):
                self.hindi_url = hindi_url
            else:
                log.warning("the Hindi whisper-server didn't come up; the main one does it")
                self._end(self.hindi_proc)
                self.hindi_proc = None

    # ---- the Hindi server on demand -------------------------------------------------

    def want_hindi(self, why: str) -> threading.Event:
        """The Hindi line can matter (why): load the Hindi server if it's off, on its own
        thread. Returns an Event set once it's up or the load failed (check hindi_ready).
        Never while a game runs or the English server is off."""
        with self._hi_lock:
            self._hi_last = time.monotonic()
            if self.hindi_url is not None or not self.hindi_on_demand or self._off \
                    or self.gaming:
                done = threading.Event()
                done.set()
                return done
            if self._hi_loading is not None:
                return self._hi_loading
            self._hi_loading = threading.Event()
            loading = self._hi_loading
        threading.Thread(target=self._hindi_up, args=(why, loading), daemon=True,
                         name="whisper-hindi-load").start()
        return loading

    def _hindi_up(self, why: str, loading: threading.Event) -> None:
        t = time.monotonic()
        port = int(self.cfg.get("hindi_port", 8767))
        url = f"http://127.0.0.1:{port}"
        proc = None
        try:
            log.info("whisper: loading the Hindi server (turbo) because %s", why)
            proc = self._launch(self._path("hindi_model"), port)
            ok = self._wait_up(proc, url, min(self._wait_s, 15.0))
            if ok and not self.gaming and not self._off and not self._watch_stop.is_set():
                with self._hi_lock:
                    self.hindi_proc, self.hindi_url = proc, url
                    self._hi_last = time.monotonic()
                proc = None
                self.hindi_load_s = time.monotonic() - t
                log.info("whisper: Hindi server loaded in %.1f s", self.hindi_load_s)
            elif not ok:
                log.warning("whisper: the Hindi server didn't come up; no Hindi line")
        except Exception:
            log.exception("whisper: couldn't load the Hindi server")
        finally:
            self._end(proc)                          # not kept (failed, game, stopping)
            with self._hi_lock:
                self._hi_loading = None
            loading.set()

    def _hindi_down(self, why: str) -> None:
        with self._hi_lock:
            proc, self.hindi_proc, self.hindi_url = self.hindi_proc, None, None
        if proc is not None:
            self._end(proc)
            log.info("whisper: Hindi server unloaded (%s)", why)

    def _hindi_upkeep(self) -> None:
        """Keep it loaded while ElevenLabs is paused for credit (every command may need
        the Hindi line); otherwise unload it `hindi_idle_s` after its last use."""
        try:
            from . import hearing, spend
            # Paused for credit, or he chose local hearing (jarvis.hearing, 2026-11-27).
            local = hearing.local_only()
            paused = local or spend.paused("elevenlabs")
        except Exception:
            paused = local = False
        if self.gaming or self._off:
            return
        if paused:
            if self.hindi_url is None and self._hi_loading is None:
                self.want_hindi("you chose local hearing" if local
                                else "ElevenLabs is paused for credit")
            return
        if self.hold_hindi:
            if self.hindi_url is None and self._hi_loading is None:
                self.want_hindi("control mode is on")     # a game took it down meanwhile
            return
        idle = float(self.cfg.get("hindi_idle_s", 2.5))
        if self.hindi_url is not None and self._hi_busy == 0 \
                and time.monotonic() - self._hi_last >= idle:
            self._hindi_down(f"unused for {idle:g} s")

    # ---- the passes ---------------------------------------------------------------------

    def _post(self, url: str, audio: np.ndarray, language: str | None, timeout: float,
              prompt: str = "") -> str:
        data = {"response_format": "json", "temperature": "0.0"}
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt
        try:
            r = requests.post(url + self._secret + "/inference",
                              files={"file": ("a.wav", _wav(audio), "audio/wav")},
                              data=data, timeout=timeout)
            r.raise_for_status()
        except requests.RequestException as e:   # its text names the address, and callers log it
            raise type(e)(str(e).replace(self._secret, ""), response=e.response) from None
        return str(r.json().get("text", "")).strip()

    def transcribe(self, audio: np.ndarray, timeout: float | None = None,
                   language: str | None = None, prompt: str = "") -> str:
        """language: "hi" hears Hindi / Punjabi names as sounds in Hindi script (the
        English pass turns them into English-looking nonsense); None = the server's
        default (English). Raises WhisperOff at once while it's stopped on purpose, or
        for "hi" while the on-demand Hindi server isn't loaded."""
        if self._off:
            raise WhisperOff(f"whisper is off ({self._off})")
        if language == "hi":
            limit = timeout or float(self.cfg.get("hindi_timeout", 1.5))
            if not self.hindi_on_demand:
                return self._post(self.hindi_url or self.url, audio, language, limit)
            url = self.hindi_url
            if url is None:
                raise WhisperOff("the Hindi server isn't loaded")
            with self._hi_lock:
                self._hi_busy += 1
            try:
                return self._post(url, audio, language, limit)
            finally:
                with self._hi_lock:
                    self._hi_busy -= 1
                    self._hi_last = time.monotonic()
        # prompt: only the dictionary's closest few names, for the second English pass
        # (jarvis.vocab, 2026-11-18); never a fixed word list (it made words up).
        limit = timeout or float(self.cfg.get("timeout", 3.0))
        if prompt:
            return self._post(self.url, audio, language, limit, prompt)
        return self._post(self.url, audio, language, limit)

    @staticmethod
    def _end(proc: subprocess.Popen | None) -> None:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _down(self, why: str) -> None:
        """Server(s) off; no command waits on them (ready False first)."""
        self.ready = False
        self._off = why
        with self._hi_lock:
            procs = (self.hindi_proc, self.proc)
            self.proc = self.hindi_proc = None
            self.hindi_url = None
        for proc in procs:
            self._end(proc)

    def _upkeep(self) -> None:
        """Every `game_check_s`: games (a GPU game stops both servers; its end starts the
        English one again) and whether the English server still runs (one that failed to
        start or died is started again, _later); the on-demand Hindi server every tick."""
        tick = float(self.cfg.get("upkeep_s", 0.25))
        every = float(self.cfg.get("game_check_s", 2.0))
        next_game = 0.0
        retry_at = 0.0 if self.ready or self.gaming else self._later()
        while not self._watch_stop.wait(tick):
            now = time.monotonic()
            if now >= next_game:
                next_game = now + every
                retry_at = self._game_step(retry_at)
                if self._watch_stop.is_set():
                    return
            if self.hindi_on_demand:
                self._hindi_upkeep()

    def _later(self) -> float:
        """When to start it again after a failure: RETRY_S from now, twice as long after
        each further one."""
        pause, self._pause = self._pause, min(RETRY_MAX_S, self._pause * 2)
        return time.monotonic() + pause

    def _game_step(self, retry_at: float) -> float:
        game = game_now(self._games) if self._games is not None else None
        if game:
            if not self.gaming:
                self.gaming = game
                log.info("whisper: %s is running: whisper-server(s) stopped so the game has "
                         "the graphics card (Scribe and Parakeet hear meanwhile)", game)
                self._down(f"{game} has the graphics card")
            return retry_at
        if self.ready and self.proc is not None and self.proc.poll() is not None:
            code = self.proc.poll()
            if time.monotonic() - self._up_at >= STEADY_S:
                self._pause = RETRY_S
            log.warning("whisper: the server stopped by itself (exit code %s); Parakeet hears "
                        "meanwhile, starting it again in %.0f s", code, self._pause)
            self._down("it stopped by itself")
            return self._later()
        if not self.gaming and (self.ready or time.monotonic() < retry_at):
            return retry_at
        was, self.gaming = self.gaming, None
        t = time.monotonic()
        try:
            self._up(self._wait_s)
        except Exception as e:
            self._off = "starting again failed"
            log.warning("whisper: couldn't start again%s (%s); trying again in %.0f s",
                        f" after {was}" if was else "", e, self._pause)
            return self._later()
        if self._watch_stop.is_set():                # Jarvis stopped meanwhile
            self._down("stopped")
            return retry_at
        self.restart_s = time.monotonic() - t
        log.info("whisper: %swhisper-server back in %.1f s", f"{was} ended: " if was else "",
                 self.restart_s)
        return retry_at

    def stop(self) -> None:
        self._watch_stop.set()
        self._down("stopped")
