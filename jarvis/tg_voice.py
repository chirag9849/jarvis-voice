"""Voice notes from his Telegram bot (design note: "some feature where I can speak to
my Telegram bot and it can do things for me on the PC, because then it's way closer to my
face ... Maybe if I can send it a voice recording also, that is also fine").

Telegram bots take no live calls: he records a voice note (hold the mic button) in the bot
chat; this module says whether a message carries usable audio (`accept`) and turns the
downloaded file into words (`hear`). The caller (the Telegram link) downloads the file with
the token (`fetch`: this module never sees it) and runs the words like a typed command.

Hearing order (`hear`, whole call under `DEADLINE_S` 8 s, synchronous):
 1. ElevenLabs Scribe, one shot on the file as sent (OGG/Opus, mp3, m4a, wav: no decoder
    needed), the same keyterms as the live hearing (app names + his names, 50 x 20
    characters), language detected, charged in the spend ledger (purpose "telegram voice").
    Skipped when he chose local hearing (`jarvis.hearing`), ElevenLabs is out of credit or
    has no key.
 2. This PC's Whisper English server (free). Needs PCM: `_decode` (soundfile if it is ever
    installed, else a WAV file via the standard library). Never started here and off while
    a GPU game runs (a design rule). Parakeet only when the app hands over a callable
    (`enable(parakeet=...)`); it is not reachable from here otherwise.
 3. Both heard: Scribe is the main hearing (`scribe.choose`), Whisper the second (`alt`);
    Hindi letters go to `hindi` and `text` is then Roman letters when no English hearing
    exists.
Nothing heard: a one-line reply that says why. No key, token or audio is logged.
"""
from __future__ import annotations

import io
import logging
import threading
import time
import wave
from dataclasses import dataclass
from typing import Callable

import numpy as np

log = logging.getLogger("jarvis")

RATE = 16000
DEADLINE_S = 8.0
SCRIBE_TIMEOUT_S = 6.0
DEFAULTS = {"enabled": True, "max_s": 60, "max_bytes": 2_000_000}
PURPOSE = "telegram voice"

# mime -> (file name, content type) for the upload; every one Scribe reads directly.
_KINDS = {
    "audio/ogg": ("voice.ogg", "audio/ogg"), "audio/opus": ("voice.ogg", "audio/ogg"),
    "application/ogg": ("voice.ogg", "audio/ogg"),
    "audio/mpeg": ("audio.mp3", "audio/mpeg"), "audio/mp3": ("audio.mp3", "audio/mpeg"),
    "audio/mp4": ("audio.m4a", "audio/mp4"), "audio/x-m4a": ("audio.m4a", "audio/mp4"),
    "audio/m4a": ("audio.m4a", "audio/mp4"), "audio/aac": ("audio.aac", "audio/aac"),
    "audio/wav": ("audio.wav", "audio/wav"), "audio/x-wav": ("audio.wav", "audio/wav"),
    "audio/wave": ("audio.wav", "audio/wav"), "audio/vnd.wave": ("audio.wav", "audio/wav"),
    "audio/webm": ("audio.webm", "audio/webm"), "audio/flac": ("audio.flac", "audio/flac"),
    "audio/x-flac": ("audio.flac", "audio/flac"),
}

NO_AUDIO = "I couldn't hear anything in that."
VIDEO_NOTE = ("Round video messages aren't supported. Send a voice note (hold the mic "
              "button) instead.")
OFF = "Voice notes are turned off."

_lock = threading.Lock()
_on = False
_cfg: dict = dict(DEFAULTS)
_x: dict = {}                   # fakes / hooks from enable()
_durations: dict[str, float] = {}   # file_id -> seconds Telegram said (for the ledger)
_scribe = None                  # built on first use


@dataclass
class Heard:
    text: str
    alt: str | None = None
    hindi: str | None = None
    via: str = ""               # "scribe", "scribe+whisper", "whisper", "parakeet"
    ms: int = 0
    language: str | None = None


def enable(cfg: dict | None = None, **fakes) -> None:
    """The app's startup. cfg: this module's settings (DEFAULTS) plus optionally `stt`
    (the [stt] section, for building Scribe). Hooks the app passes (all optional):
    scribe, whisper, parakeet (callable audio -> text), memory, local_only(), paused(),
    gaming(), soundfile (module), decode(data, mime) -> audio, clock()."""
    global _on, _cfg, _x, _scribe
    c = dict(DEFAULTS)
    c.update({k: v for k, v in (cfg or {}).items() if v is not None})
    with _lock:
        _cfg, _x, _on = c, dict(fakes), bool(c.get("enabled", True))
        _scribe = None
        _durations.clear()


def disable() -> None:
    global _on
    _on = False


def enabled() -> bool:
    return _on


# ---- what a message carries ---------------------------------------------------------------

def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def accept(msg: dict) -> tuple[str, str] | str:
    """(file_id, mime) for a voice note / audio file within the limits; a short reply for
    too long, too big or an unsupported kind; "" when the message has no audio at all."""
    if not isinstance(msg, dict):
        return ""
    media = msg.get("voice") or msg.get("audio")
    note = msg.get("video_note")
    if not media and not note:
        return ""
    if not _on:
        return OFF
    if not media:
        return VIDEO_NOTE
    if not isinstance(media, dict) or not media.get("file_id"):
        return NO_AUDIO
    fid = str(media["file_id"])
    mime = str(media.get("mime_type") or ("audio/ogg" if msg.get("voice") else "")).lower()
    mime = mime.split(";")[0].strip()
    max_s, max_b = _num(_cfg.get("max_s"), 60), _num(_cfg.get("max_bytes"), 2_000_000)
    dur = _num(media.get("duration"))
    if dur > max_s:
        return f"That voice note is too long ({dur:.0f} s). Keep it under {max_s:.0f} s."
    size = _num(media.get("file_size"))
    if size > max_b:
        return (f"That audio is too big ({size / 1e6:.1f} MB). "
                f"Keep it under {max_b / 1e6:.1f} MB.")
    if mime not in _KINDS:
        return f"I can't read {mime or 'that kind of'} audio. Send a voice note instead."
    with _lock:
        if len(_durations) > 200:
            _durations.clear()
        if dur > 0:
            _durations[fid] = dur
    return fid, mime


# ---- decoding (only for the local hearing) -------------------------------------------------

def _soundfile():
    if "soundfile" in _x:
        return _x["soundfile"]
    try:
        import soundfile
        return soundfile
    except Exception:
        return None


def _resample(a: np.ndarray, rate: int) -> np.ndarray:
    if rate == RATE or a.size == 0:
        return a.astype(np.float32)
    n = int(round(a.size * RATE / rate))
    return np.interp(np.linspace(0, a.size - 1, n), np.arange(a.size), a).astype(np.float32)


def _decode(data: bytes, mime: str = "") -> np.ndarray | None:
    """16 kHz mono float32, or None when nothing here can decode it. soundfile first (its
    libsndfile reads Opus / OGG / FLAC / WAV, if it is ever installed), then WAV through
    the standard library; there is no Opus decoder otherwise."""
    if "decode" in _x:
        return _x["decode"](data, mime)
    sf = _soundfile()
    if sf is not None:
        try:
            a, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
            return _resample(np.asarray(a).mean(axis=1), int(rate))
        except Exception as e:
            log.debug("tg_voice: soundfile couldn't read it (%s)", type(e).__name__)
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(data)) as w:
                ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
                raw = w.readframes(w.getnframes())
            if width == 2:
                a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
            elif width == 1:
                a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
            elif width == 4:
                a = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
            else:
                return None
            if ch > 1:
                a = a[: a.size // ch * ch].reshape(-1, ch).mean(axis=1)
            return _resample(a, rate)
        except Exception as e:
            log.debug("tg_voice: wav read failed (%s)", type(e).__name__)
    return None


# ---- the hearings --------------------------------------------------------------------------

def _get_scribe():
    global _scribe
    if "scribe" in _x:
        return _x["scribe"]
    with _lock:
        if _scribe is None:
            from .scribe import Scribe
            _scribe = Scribe(dict(_cfg.get("stt") or {}))
        return _scribe


def _local_only() -> bool:
    if "local_only" in _x:
        return bool(_x["local_only"]())
    from . import hearing
    return hearing.local_only()


def _paused() -> bool:
    if "paused" in _x:
        return bool(_x["paused"]())
    from . import spend
    return spend.paused("elevenlabs")


def _gaming() -> bool:
    if "gaming" in _x:
        return bool(_x["gaming"]())
    return False


def _terms(scribe) -> list[str]:
    from .scribe import live_keyterms
    try:
        return live_keyterms(scribe.keyterms(_x.get("memory")))
    except Exception:
        log.debug("tg_voice: no keyterms", exc_info=True)
        return []


def _local(audio: np.ndarray, budget: float) -> tuple[str, str]:
    """(text, who) from this PC's models; ("", "") when none can hear."""
    from .whisper import looks_made_up
    wh = _x.get("whisper")
    if wh is not None and getattr(wh, "ready", False) and not getattr(wh, "gaming", None) \
            and not _gaming():
        try:
            text = str(wh.transcribe(audio, timeout=max(1.0, budget))).strip()
            if text and not looks_made_up(text):
                return text, "whisper"
        except Exception as e:
            log.info("tg_voice: whisper didn't hear it (%s)", type(e).__name__)
    pk = _x.get("parakeet")
    if pk is not None:
        try:
            text = str(pk(audio) or "").strip()
            if text and not looks_made_up(text):
                return text, "parakeet"
        except Exception as e:
            log.info("tg_voice: parakeet didn't hear it (%s)", type(e).__name__)
    return "", ""


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def hear(file_id: str, mime: str, fetch: Callable[[str], bytes]) -> Heard | str:
    """Words from a voice note, or a short reply saying why not. Never raises."""
    t0 = time.monotonic()
    try:
        return _hear(file_id, mime, fetch, t0)
    except Exception as e:
        log.warning("tg_voice: failed (%s)", type(e).__name__)
        return "I couldn't hear that voice note (something went wrong)."


def _hear(file_id: str, mime: str, fetch, t0: float) -> Heard | str:
    if not _on:
        return OFF
    try:
        data = fetch(file_id)
    except Exception as e:
        log.info("tg_voice: download failed (%s)", type(e).__name__)
        return "I couldn't download that voice note."
    if not data:
        return NO_AUDIO
    if len(data) > _num(_cfg.get("max_bytes"), 2_000_000):
        return "That audio is too big."
    mime = str(mime or "").lower().split(";")[0].strip()
    name, ctype = _KINDS.get(mime, ("voice.ogg", "audio/ogg"))
    with _lock:
        seconds = _durations.pop(file_id, 0.0)

    scribe = _get_scribe()
    local_mode, paused = _local_only(), _paused()
    has_key = bool(getattr(scribe, "has_key", False))
    cloud_ok = has_key and not local_mode and not paused
    if not cloud_ok:
        why = ("you're on local hearing" if local_mode else
               "ElevenLabs is out of credit" if paused else "there's no ElevenLabs key")
    else:
        why = ""

    audio = _decode(data, mime)
    if audio is not None and not seconds:
        seconds = len(audio) / RATE
    if not seconds:
        seconds = max(1.0, len(data) * 8 / 24000.0)    # Telegram's opus is ~24 kbit/s
    if audio is not None and not audio.size:
        audio = None

    deadline = t0 + DEADLINE_S
    local: dict = {}
    th = None
    if audio is not None:
        def run_local():
            local["text"], local["who"] = _local(
                audio, deadline - time.monotonic() - 0.5)
        th = threading.Thread(target=run_local, daemon=True, name="tg-voice-local")
        th.start()

    cloud, language, err = "", None, ""
    if cloud_ok:
        try:
            terms = _terms(scribe)
            budget = min(SCRIBE_TIMEOUT_S, max(1.0, deadline - time.monotonic()))
            cloud, language = scribe.transcribe_file(
                data, name, ctype, seconds, terms, purpose=PURPOSE, timeout=budget)
        except Exception as e:
            err = scribe.redact(str(e)) if hasattr(scribe, "redact") else type(e).__name__
            log.info("tg_voice: scribe failed (%s)", err[:120])
    if th is not None:
        th.join(max(0.0, deadline - time.monotonic()))
    ltext, who = local.get("text", ""), local.get("who", "")

    from .hinglish import has_hindi, romanize
    from .scribe import choose
    from .whisper import looks_made_up
    cloud = (cloud or "").strip()
    if cloud and (looks_made_up(cloud) and not has_hindi(cloud)):
        cloud = ""
    if cloud:
        names = scribe.names_only(_terms(scribe)) if hasattr(scribe, "names_only") else []
        c = choose(cloud, (ltext, ""), {"whisper": ltext if who == "whisper" else "",
                                        "parakeet": ltext if who == "parakeet" else ""},
                   names)
        via = f"scribe+{who}" if ltext else "scribe"
        text = c.text.strip()
        if not text:
            text = romanize(cloud).strip() if has_hindi(cloud) else cloud
        alt = (c.alt or "").strip() or None
        if alt == text:
            alt = None
        return Heard(text, alt, (c.hindi or "").strip() or None, via, _ms(t0), language)
    if ltext:
        return Heard(ltext, None, None, who, _ms(t0), None)

    # Nothing heard words: say why.
    if cloud_ok and not err:
        return NO_AUDIO                      # Scribe answered, with nothing in it
    if audio is None:
        if cloud_ok:
            return ("Voice notes need the internet hearing and it didn't answer "
                    f"({err or 'no answer'}); I can't decode Telegram's audio here "
                    "without the soundfile package.")
        return (f"Voice notes need ElevenLabs hearing ({why}, and I can't decode "
                "Telegram's audio without the soundfile package).")
    if cloud_ok:
        return ("Voice notes need the internet hearing and it didn't answer "
                f"({err or 'no answer'}).")
    return f"I couldn't hear anything in that ({why}; this PC's hearing found no words)."
