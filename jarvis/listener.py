"""The ears: mic -> wake word -> voice check -> live text -> end of speech -> final text.

Runs on one background thread that reads the mic in 80 ms blocks. All models
here run on the CPU; no speech model is in memory until one is needed (jarvis.speechmodels).

States
  idle       only the wake word model runs (about 1 ms per block)
  listening  after "Hey Jarvis": Scribe's live words into the box, watching for silence
  busy       final transcript, voice check and the action; the mic only feeds the stop
             word's ears and the second-"Hey Jarvis" check
A second "Hey Jarvis" while listening or busy starts the command over (_second_wake).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
import sherpa_onnx
import sounddevice as sd
from livekit.wakeword import WakeWordModel

from . import commands, listen_after, micwatch, quicklane, realtime, timing, turn, vocab
from . import early as early_work
from .overlay import Overlay
from .pcaudio import OutputMeter
from .speechmodels import BACKUP_KEEP_S, STREAM_KEEP_S, OnDemand, SpeechModels, _path
from .voiceid import VoiceID
from .vocab import hotwords, memory_names, second_pass as vocab_second_pass

log = logging.getLogger("jarvis")
RATE = 16000
BLOCK = 1280                      # 80 ms, the wake word model's step
# The parts of jarvis.realtime that need the short voice detector (jarvis.turn).
FAST_PARTS = {"commit", "prepare", "ask_early", "smart_end", "act_early"}
RECOMMITS = 3                     # he went on so often: Scribe is asked at the end, as before
WAKE_CLIP_S = 1.6                 # audio kept before the detection, for the voice check
UNSURE_STOCK = 0.1                # personal-only wakes under this stock score may be talk
# A "soft" wake: only the stock model, under this score, while his trained model stays
# under SOFT_PERSONAL (2026-11-18: talk woke it at 0.31 / 0.37 with his model at 0.0;
# his real ones there scored 0.32-0.50): checked like an unsure wake (_check_wake).
SOFT_STOCK = 0.5
SOFT_PERSONAL = 0.5
# While the PC plays sound, his trained model at this score or more is a wake to check
# (design note: "I said hey Jarvis like 5 to 6 times when it was playing
# Spotify and it didn't pick it up one time": over the music his model scored 0.58-0.78,
# under its 0.9 trigger, and the stock model 0.001-0.07). Only with a voice heard in the
# room over the PC's sound, and checked like an unsure wake (Whisper must hear it).
PLAY_TRIGGER = 0.5
# While a video or song plays, only a wake "strong over the sound" skips the wake check
# (design note: "it wakes falsely a lot from YouTube / Netflix / Spotify"). On 11-12
# Dec a show's "Pause." woke it at stock 0.52 with his model at 0.0, and a video's lines
# at his model 0.54-0.96 with the stock one at 0.001-0.02, the sound check saying "voice"
# for them and voice id off. Strong = the stock model at PLAY_SURE_STOCK or more with his
# model at its own trigger, or the stock model at PLAY_SURE_STOCK_ALONE or more on its
# own. Anything weaker is checked like an unsure wake and needs a yes. Config: [wake]
# play_sure_stock, play_sure_stock_alone. Nothing changes while no media plays.
PLAY_SURE_STOCK = 0.7
PLAY_SURE_STOCK_ALONE = 0.85
# A wake that just missed: his model or the stock one at this much with no wake. Up to
# NEAR_KEEP of them in the NEAR_S before a wake go in its log line (25 Dec 2026: a "Hey
# Jarvis" he had to say again left no trace). Scores only, no sound.
NEAR_HIS, NEAR_STOCK = 0.5, 0.15
NEAR_S, NEAR_KEEP = 15.0, 3
# His model fires before "Jarvis" is over; the stock one follows 80-240 ms later. At
# LOOK_STOCK in the next LOOK_BLOCKS an unsure wake's box shows without waiting for its
# check (~0.2 s Whisper, ~0.9 s Scribe), which still decides if anything runs. Chosen on
# his wakes before 18 Dec 2026; replay of 18-25 Dec: sooner for 17 of 53 real ones,
# 0 of 4 false (all 4 with PC sound, where it never looks) (25 Dec).
LOOK_STOCK, LOOK_BLOCKS = 0.5, 3
DEBOUNCE_S = 1.5
REWAKE_AFTER_S = 1.5              # no second "Hey Jarvis" this soon after the first one
NOTE_S = 2.0                      # a note after an unanswered question stays this long
BUSY_KEEP_S = 15.0                # sound kept while a command is heard, for control mode
MIC_NOTE_S = 12.0                 # a note about the mic itself (jarvis.micwatch) stays this long
MIC_HELP_S = 30.0                 # ...and one with something to do or to say first
MIC_LOOK_MAX_S = 60.0             # slowest look for his mic when switching back keeps failing
MIC_RETRY_MAX_S = 30.0            # slowest try to open a mic that stays gone
READ_LOOK_S = 5.0                 # how often the mic read is looked at...
READ_HUNG_LOOKS = 4               # ...the same one this many looks later (20 s) never returns
READ_HUNG_MAX = 3                 # this many reads left behind: only say so
BAD_LISTEN_BLOCKS = 12            # this many failed blocks in a row (~1 s) end a listen
BAD_NOTE_BLOCKS = 125             # ... and this many (~10 s) are said in the box
NOT_LATIN = re.compile(r"[\u0370-\u1fff\u3040-\uffff]")
WAKE_CHECK_WAIT_S = 0.8           # longest wait for the unsure wake's check after the words
NEAR_WAKE_HIS = 0.95              # his model this sure: see unchecked_near_wake
WAKE_WHISPER_TIMEOUT_S = 1.0      # Whisper on the wake clip (~0.15 s); ElevenLabs waits on it
# A command that pauses after one of these words probably isn't finished.
DANGLING = {"on", "the", "a", "an", "to", "and", "of", "for", "in", "my", "play", "open",
            "search", "with", "from", "some", "me", "is", "at", "by", "or"}


# "Hey Jarvis" inside the words (design note: "Hey Jarvis shouldn't catch another
# hey Jarvis within it ever"), as the hearings write it: "Hey, Jarvis", "Hey Javis",
# "hey jarvis.", "Hi Jarvis", the Hindi pass's "हे जार्विस" (romanised "he jarvis").
# Only with a greeting in front: "bye Jarvis" is how he turns Jarvis off.
_HEY = r"(?:hey|heyy|hay|hei|hi|hai|he)"
_JARVIS = r"(?:jarvis|javis|jarvas|jarves|jervis|jarvish|jarviz|jarviza|jaravis|jarwis)"
_HEY_RE, _JARVIS_RE = re.compile(f"^{_HEY}$"), re.compile(f"^{_JARVIS}$")
_HEY_JARVIS_RE = re.compile(f"^{_HEY}{_JARVIS}$")          # "Hey-Jarvis", "हेजार्विस"


def wake_drop_reason(meta: dict) -> str | None:
    """Why a finished listen must not run (its wake wasn't "Hey Jarvis"), else None. A
    wake that needs a yes (over loud sound, 2026-11-18) is dropped without one."""
    if meta.get("not_jarvis"):
        return "every hearing said no"
    if meta.get("needs_yes") and meta.get("unsure"):
        return "no yes in time"
    return None


def is_soft_wake(stock: float, personal: float, by_stock: bool, unsure: bool,
                 personal_on: bool = True) -> bool:
    """Only the stock model fired, under SOFT_STOCK, and his trained model says no (under
    SOFT_PERSONAL): checked and gated like an unsure wake (2026-11-18 11:21, talk at
    stock 0.31 with his model at 0.006)."""
    return (not unsure and by_stock and personal_on and stock < SOFT_STOCK
            and personal < SOFT_PERSONAL)


def strong_over_sound(stock: float, personal: float, personal_threshold: float | None,
                      sure: float = PLAY_SURE_STOCK,
                      alone: float = PLAY_SURE_STOCK_ALONE) -> bool:
    """A wake while media plays that needs no wake check: both models clearly on it, or
    the stock model very sure on its own (personal_threshold None: no trained model)."""
    if stock >= alone:
        return True
    return (personal_threshold is not None and stock >= sure
            and personal >= personal_threshold)


def wake_heard_ok(source: str, text: str, loose: bool = False) -> bool:
    """Does this hearing of the wake clip say "Hey Jarvis" (Listener._check_wake)? Whisper
    heard it with no hint: "Jarvis" anywhere. ElevenLabs had "Jarvis" as a hint, which can
    put the word into other talk: only "Hey Jarvis" or "Jarvis" on its own. loose (a soft
    wake: the stock "Hey Jarvis" model already fired): Whisper's hearing also counts when
    it starts with "Hey" (it writes his "Jarvis" as "Jairus", "Chivvies", "jobless": 5 of
    5 real soft wakes on 2026-11-18 started "Hey", the talk ones didn't)."""
    from .hinglish import romanize
    words = re.findall(r"[a-z]+", romanize(text or "").lower())
    if source != "scribe":
        if loose and words and (_HEY_RE.match(words[0]) or _HEY_JARVIS_RE.match(words[0])):
            return True
        return any(_JARVIS_RE.match(w) for w in words)
    if len(words) == 1:
        return bool(_JARVIS_RE.match(words[0]) or _HEY_JARVIS_RE.match(words[0]))
    return any(_HEY_RE.match(a) and _JARVIS_RE.match(b) for a, b in zip(words, words[1:])) \
        or any(_HEY_JARVIS_RE.match(w) for w in words)


def short_hey(text: str) -> bool:
    """Whisper's usual miss of his "Hey Jarvis": "Hey, John.", "Hey guys, it's". Counts only
    with his own model at its trigger (Listener._his_sure). 25 Dec 2026: 25 of 25 saved wakes
    heard like this at 0.9+ were real; those where nothing ran had it under 0.5 (15 of 15)."""
    from .wakecheck import MAX_WORDS
    words = re.findall(r"[a-z]+", (text or "").lower())
    return 1 < len(words) <= MAX_WORDS and words[0] in ("hey", "heyy", "hay")


def unchecked_near_wake(box: dict, meta: dict) -> bool:
    """The cloud check failed, his own model was very sure (NEAR_WAKE_HIS) and Whisper heard
    "Hey, J...": unsure, not a no (25 Dec 2026 02:06: his "Hey Jarvis" at 0.990, heard as
    "Hey, John.", was dropped while ElevenLabs couldn't be reached). Only a J or Ch name:
    a video's "Hey guys" stays a no. While the PC plays sound, only when the frame-by-frame
    check heard a voice in the room: a video's own "Hey, Jack." must never run."""
    said = str(box.get("whisper") or "")
    if meta.get("room") != "voice" and (meta.get("room") is not None or meta.get("pc_playing")):
        return False
    return ("scribe_error" in box and "scribe" not in box and meta.get("echo") != "echo"
            and (meta.get("personal") or 0.0) >= NEAR_WAKE_HIS and short_hey(said)
            and re.findall(r"[a-z]+", said.lower())[1].startswith(("j", "ch")))


def only_name(text: str, alt: str = "") -> bool:
    """Just "Jarvis," was heard, and the second hearing has nothing else either."""
    from .wakecheck import sounds_like_jarvis
    said = re.findall(r"\w+", (text or "").lower())
    return len(said) == 1 and bool(_JARVIS_RE.match(said[0])) and \
        all(_HEY_RE.match(w) or sounds_like_jarvis(w)
            for w in re.findall(r"\w+", (alt or "").lower()))


_LEAD = " \t\r\n,.;:!?-–—।'\"…"


def after_wake(text: str) -> tuple[str, bool]:
    """(the words after the LAST "Hey Jarvis" in text, whether it had one). "Open
    YouTube. Hey Jarvis, open Netflix." -> ("open Netflix.", True); "... Hey Jarvis." ->
    ("", True): nothing said after it yet."""
    if not text:
        return text or "", False
    from .hinglish import romanize
    words = [(m.end(), re.sub(r"[^a-z]", "", romanize(m.group(0)).lower()))
             for m in re.finditer(r"\S+", text)]
    cut = None
    for i, (end, w) in enumerate(words):
        if _HEY_JARVIS_RE.match(w) or (i and _JARVIS_RE.match(w)
                                       and _HEY_RE.match(words[i - 1][1])):
            cut = end
    if cut is None:
        return text, False
    return text[cut:].lstrip(_LEAD).strip(), True


def hear_english(wh, audio: np.ndarray, app, out: dict) -> None:
    """Whisper's English pass with his name dictionary, into `out` ("text", and "first" /
    "prompt" when a second pass ran). For _finish and the early pass (jarvis.early)."""
    out["text"] = wh.transcribe(audio)
    # His name dictionary (jarvis.vocab): a name that sounds misheard -> heard again with
    # only the closest few names as the prompt.
    again, prompt = vocab_second_pass(wh, audio, out["text"], getattr(app, "memory", None),
                                      getattr(app, "cfg", None))
    if prompt:
        out["first"], out["prompt"] = out["text"], prompt
        out["text"] = again


def light_onnx():
    """Session options for the stock wake model: one thread, no spin-waiting. By default
    onnxruntime spun every CPU thread between 80 ms chunks: ~280% of a core while Jarvis
    sat idle, for the same scores and speed (measured 2026-11-17)."""
    from onnxruntime import SessionOptions
    o = SessionOptions()
    o.intra_op_num_threads = 1
    o.inter_op_num_threads = 1
    o.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return o


def open_mic(device: int | None, is_wasapi: bool = True, callback=None,
             tries: int = 3, wait: float = 1.0) -> sd.InputStream:
    """Open and start a 16 kHz mono mic stream. Retries because a mic can refuse to
    start for a moment (2026-11-17: both mics failed once in the mic test, then
    worked a minute later)."""
    for attempt in range(1, tries + 1):
        stream = None
        try:
            stream = sd.InputStream(device=device, samplerate=RATE, channels=1, dtype="float32",
                                    blocksize=BLOCK, callback=callback,
                                    extra_settings=sd.WasapiSettings(auto_convert=True)
                                    if is_wasapi else None)
            stream.start()
            return stream
        except Exception as e:
            if stream is not None:
                stream.close()
            log.warning("mic %s didn't start (try %d of %d): %s", device, attempt, tries, e)
            if attempt == tries:
                raise
            time.sleep(wait)
    raise RuntimeError("unreachable")


def _refresh_devices() -> None:
    """Re-read the device list (PortAudio caches it), e.g. after a mic was replugged.
    Only safe when no stream is open."""
    try:
        sd._terminate()
    except Exception as e:
        # Not running: the last _initialize failed (the Windows audio service was
        # restarting). It must still be started again, or no mic ever opens (2026-12-25).
        log.info("couldn't close PortAudio first: %s", e)
    try:
        sd._initialize()
    except Exception:
        log.exception("couldn't refresh the device list")


def find_input_device(name_part: str) -> tuple[int | None, bool]:
    """(device index, is WASAPI). Prefers a WASAPI mic whose name contains name_part."""
    wasapi = None
    for i, api in enumerate(sd.query_hostapis()):
        if api["name"] == "Windows WASAPI":
            wasapi = i
    if name_part:
        for i, d in enumerate(sd.query_devices()):
            if (d["max_input_channels"] > 0 and d["hostapi"] == wasapi
                    and name_part.lower() in d["name"].lower()):
                return i, True
        log.warning("mic containing %r not found; using the default mic", name_part)
    return None, False


class Listener(SpeechModels):
    # Optional parts, off unless __init__ sets them up (also keeps test doubles simple).
    loop = None
    echo = None
    learner = None
    aec = None               # jarvis.aec.AlignedEcho / EchoCancel when echo cancelling is on
    _hide_at = 0.0           # hide the box then (a note after a question), listener thread
    stop_model = None        # jarvis.stopword.PersonalStop (set in __init__ when trained)
    on_stop = None           # the app's "terminate" callback
    idle_stop = None         # a countdown is up while idle: what "terminate" calls
    _idle_ear = (None, None) # (that callback, its own stream for the stop word)
    idle_stop_words = ()     # ...and these call it too ("stop", "skip": a routine's countdown)
    _stop_at = 0.0
    _wake_meta: dict = {}
    _control = None
    ear = None               # jarvis.stopword.SpokenStop (set in __init__)
    stop_word = "terminate"

    def _stop_ear(self):
        if self.ear is None:
            from .stopword import SpokenStop
            self.ear = SpokenStop(self.stop_word, self.online, folder=None)
        elif isinstance(self.ear, Future):
            self.ear = self.ear.result()         # still loading just after a start: wait
        return self.ear

    @property
    def control(self):
        """jarvis.control_live's session, while control mode is on. It reads both local models."""
        return self._control

    @control.setter
    def control(self, value) -> None:
        for model in (getattr(self, "online", None), getattr(self, "final", None)):
            if isinstance(model, OnDemand):
                model.hold(value is not None)
        if value is not None and isinstance(getattr(self, "online", None), OnDemand):
            self.online.get()    # set by the command's thread: the mic loop never waits for this load
        self._control = value
    _no_box = False          # listening without the box (sound playing)
    _unsure = False          # this wake might be talk: no live words in the box
    _input_stop = False      # he clicked or typed while Jarvis listened (stop_for_input)
    _soft = False            # ...because only the stock model barely fired (SOFT_STOCK)
    _play_wake = False       # media played at this wake: the check is strict (no "Hey ...")
    # The mic itself (jarvis.micwatch, design note): the one in use, whether it is a
    # fallback because his own (config audio.device) is missing, and the look for his.
    _mic_name = ""
    _on_fallback = False
    _named_back = False      # set by the look thread: his mic is back, switch to it
    _looking = False
    _look_every = micwatch.RECHECK_S
    voicelog = None          # jarvis.voicelog.VoiceLog: keeps what was heard (app sets it)
    _raw_block = None        # this block before echo cancelling (None: it didn't run)
    _wake_clip = None        # the audio that woke Jarvis, for the voice log
    _his_sure = False        # his model at its trigger, not the PC's own sound: short_hey counts
    _look = 0                # blocks left in which the stock model may show the box (_second_look)
    _near = None             # wakes that just missed, [last seen, his model, stock] (_note_near)
    _wake_check = None       # (done Event, result dict): an unsure wake's words (_check_wake)
    _observe_after = 0.0     # the learner skips the first moments after a reset
    wake = None              # the stock wake model (set in __init__)
    personal = None          # the owner's trained one (set in __init__)
    state = "idle"
    _app = None
    # A second "Hey Jarvis" (design note) starts the command over: each start-over
    # bumps _gen, and a finish thread whose generation is old leaves the listener, the
    # box and the sound alone (the new listen owns them).
    _gen = 0
    _finisher = None         # the finish thread of the command in progress
    _follow_request = None   # (generation, question): listen for an answer
    _relisten_gen = None     # the words ended with "Hey Jarvis": listen again
    _reset_due = False       # reset the wake models on the listener thread
    _rewake_seen_at = 0.0
    _state_lock = threading.Lock()   # generation vs a finish thread's last state change
    # sherpa-onnx isn't thread-safe (2026-11-17 crash): an old finish thread can still be
    # running while a new one starts or the listener scores a second "Hey Jarvis".
    _voice_lock = threading.Lock()   # the voice-ID extractor
    _final_lock = threading.Lock()   # Parakeet
    _hot, _hot_names = "", None      # his names for Parakeet, and what they were made from
    # The realtime cloud hearing (jarvis.scribe.LiveCall, 2026-11-18): the session of the
    # listen in progress (opened at the wake, fed from the start of speech; listener
    # thread only), and the one committed at the end of speech while _finish waits for it
    # (under _live_lock, never held for anything slow: a second "Hey Jarvis" or
    # "terminate" cancels it at once).
    _live = None
    _live_fed = False
    _live_flight = None
    _live_lock = threading.Lock()

    def __init__(self, cfg: dict, overlay: Overlay, voice: VoiceID):
        self.cfg = cfg
        self.stt = cfg["stt"]
        self.overlay = overlay
        self.voice = voice
        self._running = False
        self._thread: threading.Thread | None = None
        self.state = "idle"

        self.wake = WakeWordModel(models=[_path(cfg["wake"]["model"])], sess_options=light_onnx())
        self.wake_name = self.wake.model_names[0]
        self.threshold = voice.wake_threshold or float(cfg["wake"]["threshold"])
        log.info("wake threshold %.2f", self.threshold)
        # The owner's own "Hey Jarvis" detector (jarvis.wakeword), next to the stock one.
        self.personal = None
        self.learner = None
        self._stock_recent: deque[float] = deque(maxlen=6)    # wakeword.LOOKBACK steps
        self._model_mtime = 0.0
        self._model_checked = 0.0
        self._next_personal = None          # a reloaded model, swapped in on this thread
        self._mic_hint_at = 0.0
        if cfg["wake"].get("personal", True):
            from .wakeword import MODEL_FILE, PersonalWake
            if PersonalWake.available():
                try:
                    self._model_mtime = MODEL_FILE.stat().st_mtime
                    self.personal = PersonalWake()
                    self._floor_gates(self.personal)
                    self._log_personal("on")
                except Exception:
                    log.exception("couldn't load the personal wake word")
            if self.personal is not None and cfg["wake"].get("learn", True):
                from .wakelearn import LiveLearner
                self.learner = LiveLearner()
        # The owner's own "terminate" (jarvis.stopword), on the personal model's features.
        # on_stop is set by the app; it acts only while Jarvis is busy.
        self.stop_model = None
        self.on_stop = None
        self._stop_at = 0.0
        if self.personal is not None:
            from .stopword import PersonalStop
            if PersonalStop.available():
                try:
                    self.stop_model = PersonalStop()
                    log.info("personal stop word on (trigger %.3f)", self.stop_model.threshold)
                except Exception:
                    log.exception("couldn't load the personal stop word")

        vcfg = sherpa_onnx.VadModelConfig()
        vcfg.silero_vad.model = _path("models/silero_vad.onnx")
        vcfg.silero_vad.min_silence_duration = float(self.stt["min_silence"])
        vcfg.silero_vad.min_speech_duration = 0.2
        vcfg.silero_vad.threshold = 0.5
        vcfg.sample_rate = RATE
        self.vad = sherpa_onnx.VoiceActivityDetector(vcfg, buffer_size_in_seconds=30)

        # No speech model is loaded here (jarvis.speechmodels): the cloud does the hearing.
        self.online = OnDemand("streaming hearing", self._load_online, STREAM_KEEP_S)
        self.final = OnDemand("backup hearing (Parakeet)", self._load_final, BACKUP_KEEP_S)

        self._ring: deque[np.ndarray] = deque(maxlen=int(WAKE_CLIP_S * RATE / BLOCK) + 1)
        self._last_wake = 0.0
        self._pause_only = False
        self.stop_word = cfg["general"].get("stop_word", "terminate")
        from .stopword import SpokenStop
        # On its own thread: its 0.6 s load held up "ready" (29 Dec 2026).
        pool = ThreadPoolExecutor(1, thread_name_prefix="stop-ear")
        self.ear = pool.submit(SpokenStop, self.stop_word, self.online)
        pool.shutdown(wait=False)
        self._stop_stream = None      # listens for the stop word while a command runs
        self._app = None
        # Set by the finish thread when Jarvis asked a question; the listener thread then
        # starts listening for the answer (all sherpa-onnx use stays on one thread).
        self._follow_request: tuple[int, str] | None = None
        self.pc_sound = OutputMeter()   # its own thread; started with the listener
        # What the PC itself plays, to tell the owner's voice from a video's (loopback).
        self.loop = self.echo = None
        if cfg["wake"].get("echo_check", True):
            from .loopback import EchoJudge, Loopback
            self.loop = Loopback()
            self.echo = EchoJudge(self.loop)
            threading.Thread(target=EchoJudge.voice_level, daemon=True,
                             name="voice-level").start()
        # Take what the PC plays out of the mic, like meeting apps (design note
        # 22:25). Everything after it (wake words, voice check, speech-to-text) hears the
        # cleaned mic; the sound checks above still see the raw mic.
        self.aec = None
        mode = str(cfg.get("audio", {}).get("echo_cancel", "while_playing")).lower()
        # 2026-11-18 (owner: "Hey Jarvis" over LOUD music): "kalman" lines the reference
        # up and keeps his voice whole; "aec3" is the 2026-11-17 canceller (audio.echo_engine).
        engine = str(cfg.get("audio", {}).get("echo_engine", "kalman")).strip().lower()
        if self.loop is not None and mode in ("while_playing", "always"):
            try:
                from .aec import FarQueue, make_canceller
                self.loop.far = FarQueue()
                self.loop.far.always = mode == "always"
                self.aec = make_canceller(self.loop.far, mode, engine)
                log.info("echo cancelling on (%s, %s)", mode, engine)
            except Exception:
                log.exception("couldn't start echo cancelling")
                self.loop.far = None
        self._wake_meta: dict = {}

    def _warm_backup(self, app) -> None:
        """The cloud failed: load the backup ahead, unless Whisper is there to hear it."""
        if not getattr(getattr(app, "whisper", None), "ready", False) and isinstance(self.final, OnDemand):
            self.final.warm()

    def _hear_final(self, audio: np.ndarray) -> str:
        """The backup's (Parakeet's) words, under _final_lock. Loads it first when it isn't up."""
        if isinstance(self.final, OnDemand):
            self.final.get()                     # its word pieces are known only now
            self._refresh_hotwords(getattr(self, "_app", None))
        def hear(a: np.ndarray) -> str:
            st = self.final.create_stream(hotwords=self._hot) if self._hot else \
                self.final.create_stream()
            st.accept_waveform(RATE, a)
            self.final.decode_stream(st)
            text = st.result.text.strip()
            # v3 knows 25 languages: now and then it writes Cyrillic. The live words then.
            return "" if NOT_LATIN.search(text) else text
        text = hear(audio)
        if not text and self._pieces is not None:
            # The search the hotwords need sometimes writes nothing at all; with a little
            # silence in front it mostly does (2026-12-25: 13 empty of 303 clips -> 5).
            text = hear(np.concatenate([np.zeros(int(0.3 * RATE), np.float32), audio]))
        return text

    def _refresh_hotwords(self, app) -> None:
        """His names for Parakeet, worked out again only when they changed."""
        if self._pieces is None:
            return
        try:
            names = tuple(memory_names(getattr(app, "memory", None)))
            if names != self._hot_names:
                self._hot, n, bad = hotwords(names, self._pieces)
                self._hot_names = names
                log.info("hotwords: %d names, %d left out", n, bad)
        except Exception:
            log.exception("couldn't work out the hotwords")

    # ---- lifecycle -------------------------------------------------------

    def start(self, app) -> None:
        self._app = app
        self._running = True
        self.pc_sound.start()
        if self.loop is not None:
            self.loop.start()
        self._thread = threading.Thread(target=self._run, args=(app,), daemon=True,
                                        name="listener")
        self._thread.start()
        threading.Thread(target=self._watch_reads, args=(app,), daemon=True,
                         name="mic-watch").start()

    def stop(self) -> None:
        self._running = False
        self._close_live("Jarvis is stopping")
        self._cancel_flight("Jarvis is stopping")
        self.pc_sound.stop()
        if self.loop is not None:
            self.loop.stop()
        if self.learner is not None:
            try:
                self.learner.flush(wait=True)
            except Exception:
                log.exception("couldn't save wake learning data")
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def _open_stream(self) -> sd.InputStream:
        wanted = str(self.cfg["audio"].get("device") or "")
        device, is_wasapi = find_input_device(wanted)
        name = sd.query_devices(device, "input")["name"]
        log.info("mic: %s", name)
        was_fallback, self._mic_name = self._on_fallback, name
        self._on_fallback = bool(wanted) and device is None
        self._named_back = False
        if self._on_fallback and not was_fallback and not micwatch.any_mic(wanted):
            # His mic is unplugged (2026-11-20 17:53: Jarvis stayed on NVIDIA Broadcast's
            # mic after the webcam came back). Listen on this one; _run switches back.
            self._mic_note(micwatch.fallback_text(wanted, name))
        # A mic that has been gone for a while: one try each time, not three (the log).
        return open_mic(device, is_wasapi, tries=1 if self._mic_told_at else 3)

    def _mic_note(self, text: str, error: bool = True, seconds: float = MIC_NOTE_S) -> None:
        """A note about the mic in the box, hidden after `seconds` if nothing else
        started (the box only: no sound, no Windows notification, rule 7)."""
        try:
            self.overlay.message(text, status="Mic", error=error)
            self._hide_at = time.monotonic() + seconds
        except Exception:
            log.exception("couldn't show the mic note")

    card = ""                # the first-start card (jarvis.firstrun), until it was shown

    def _mic_opened(self, first: bool) -> None:
        """The mic delivers. Windows may still hand out silence because its privacy switch is
        off: said once per opening. Else the first-start card, which asks him to speak, goes up."""
        if self.state != "idle":
            return
        if micwatch.blocked():
            if first:
                self._mic_note(micwatch.BLOCKED, seconds=MIC_HELP_S)
            return
        if self.card:
            text, self.card, self._mic_told_at = self.card, "", 0.0
            self.overlay.message(text, status="Jarvis", full=True)
            self._hide_at = time.monotonic() + MIC_HELP_S
            from . import firstrun
            firstrun.shown()

    def _look_for_mic(self) -> None:
        """On the fallback mic: is his own mic back? Asked of Windows on a short thread of
        its own (COM), never on the listener thread; it only sets _named_back."""
        if self._looking:
            return
        self._looking = True
        wanted = str(self.cfg["audio"].get("device") or "")

        def run() -> None:
            try:
                if micwatch.named_mic_present(wanted):
                    self._named_back = True
            finally:
                self._looking = False

        threading.Thread(target=run, daemon=True, name="mic-look").start()

    def _watch_mic(self, meter, gate, frames: int, overflow: bool, now: float) -> None:
        """After every mic read: is the mic delivering all of its audio? (2026-11-20: the
        webcam sent ~63%, every app misheard him.) Says so in the box when Jarvis is idle,
        once, then every micwatch.WARN_AGAIN_S while it lasts."""
        verdict = meter.step(frames, overflow, now)
        if verdict == "low":
            share = meter.share or 0.0
            first = meter.low_run == meter.low_windows
            show = self.state == "idle" and gate.low(now)
            if first or show:
                log.warning("mic: %s delivers only %.0f%% of its audio (%d samples a "
                            "second for %d)", self._mic_name, share * 100, share * RATE, RATE)
            if show:
                self._mic_note(micwatch.low_text(share, self._mic_name))
        elif verdict == "ok":
            log.info("mic: %s delivers all of its audio again", self._mic_name)
            if gate.ok() and self.state == "idle":
                self._mic_note("Your mic is sending all of its sound again.", error=False)

    # ---- main loop ----------------------------------------------------------

    MIC_GRACE_S = 30   # how long to retry a mic that stopped working before saying so
    MIC_FIRST_S = 8    # ...and one that hasn't worked since this start
    _mic_worked = False
    _mic_told_at = 0.0       # when the box last said the mic is gone; 0 = it isn't
    _bad_blocks = 0          # blocks in a row whose processing failed (_block_failed)
    _bad_logged: dict = {}   # what failed -> when it was last logged

    # A read that never returns (a mic or driver that hangs) leaves Jarvis deaf without an
    # error. _look_at_read then leaves that thread behind and starts another; _run_id says
    # which one is the listener, so a read that does return later does nothing.
    _run_id = 0
    _reads, _reading = 0, False          # which read it is, and whether it is waiting now
    _read_lock = threading.Lock()
    _hung: tuple = ()                    # listener threads left behind in a read

    def _read(self, stream, me: int):
        return self._marked(lambda: stream.read(BLOCK), me)

    def _marked(self, call, me: int):
        """A read, or opening or closing the mic (2026-12-25: those hang with a stuck driver
        too), marked for _look_at_read; None once this thread was replaced."""
        if self._run_id != me:
            call()                       # replaced: the mark belongs to the new thread
            return None
        self._reads += 1
        self._reading = True
        try:
            got = call()
        finally:
            with self._read_lock:
                mine = self._run_id == me
                if mine:
                    self._reading = False
        return got if mine else None

    def _watch_reads(self, app) -> None:
        seen, looks = None, 0
        while self._running:
            time.sleep(READ_LOOK_S)
            try:
                seen, looks = self._look_at_read(app, seen, looks)
            except Exception:
                log.exception("the mic watch failed")

    def _look_at_read(self, app, seen: int | None, looks: int) -> tuple[int | None, int]:
        """Is the mic still in the read it was in at the last look? Counted in looks, not
        by the clock: the PC's own sleep is no hang."""
        with self._read_lock:
            now = self._reads if self._reading else None
            if now is None or now != seen:
                return now, 0
            looks += 1
            if looks == READ_HUNG_LOOKS:
                self._hung = tuple(t for t in self._hung if t.is_alive())
                again = len(self._hung) < READ_HUNG_MAX
                if again:
                    self._hung += (self._thread,)
                    self._run_id += 1
                    self._reading = False
        if looks != READ_HUNG_LOOKS:
            if looks > READ_HUNG_LOOKS:
                self._hide_note()                # no blocks come to do it (_step)
            return seen, looks
        log.error("mic: a read hasn't returned for %.0f s; %s", looks * READ_LOOK_S,
                  "opening the mic again" if again else "giving up on this mic")
        if self.state == "listening":            # what he said since then is lost
            self._drop_for_other_app(app, "", why="the mic stopped answering")
        elif not again:
            self._drop_question(app)
        if self.state == "idle":
            self._mic_note("Your mic stopped answering. Opening it again." if again else
                           "Your mic doesn't answer, so I can't hear you. Unplug it and plug "
                           "it in again.")
        if again:
            self._thread = threading.Thread(target=self._run, args=(app,), daemon=True,
                                            name="listener")
            self._thread.start()
        return seen, looks

    def _refresh(self) -> None:
        """_refresh_devices, but never under a thread still inside a read: it closes every
        open stream."""
        if not any(t.is_alive() for t in self._hung):
            _refresh_devices()

    def _run(self, app) -> None:
        """Read the mic until stopped. If the mic fails (unplugged, NVIDIA Broadcast
        restarting, taken by another app) keep retrying quietly for MIC_GRACE_S. After
        that, say so in the box and keep trying, slower and slower (MIC_RETRY_MAX_S):
        Jarvis never turns itself off over it (25 Dec 2026; until then it did).
        An error in processing a block is not the mic's: _block_failed.
        The mic itself is watched (jarvis.micwatch, 2026-11-20): a mic that delivers too
        little audio is reported in the box, and on a fallback mic (his own missing) Jarvis
        looks for his every few seconds and switches back when it returns."""
        gave_up_at, pause, last_error = None, 2.0, None
        cfg = getattr(self, "cfg", None) or {}
        watch = bool(cfg.get("audio", {}).get("mic_watch", True))
        meter, gate = micwatch.DeliveryMeter(RATE), micwatch.WarnGate()
        switching, me = False, self._run_id
        while self._running:
            stream, switch = None, False
            try:
                def opening() -> None:
                    nonlocal stream
                    stream = self._open_stream()
                self._marked(opening, me)
                if self._run_id != me:
                    return                       # another thread listens now
                meter.reset()
                if switching:
                    switching = False
                    if self._on_fallback:          # Windows lists it, PortAudio can't open it
                        self._look_every = min(MIC_LOOK_MAX_S, self._look_every * 2)
                        log.info("mic: couldn't open it yet; looking again in %.0f s",
                                 self._look_every)
                    else:
                        self._look_every = micwatch.RECHECK_S
                        log.info("mic: back on %s", self._mic_name)
                        if self.state == "idle":
                            self._mic_note(f"Back on your own mic ({self._mic_name}).",
                                           error=False)
                next_look = time.monotonic() + self._look_every
                good = 0
                while self._running:
                    got = self._read(stream, me)
                    if got is None:
                        return                   # another thread listens now
                    data, overflow = got
                    good += 1
                    if good == 2 or (self.card and good % 50 == 0):
                        self._mic_opened(good == 2)
                    if good == 50:          # ~4 s of real audio: the mic works again
                        self._mic_worked = True
                        gave_up_at, pause, last_error = None, 2.0, None
                        if self._mic_told_at:
                            self._mic_told_at = 0.0
                            log.info("mic: working again")
                            if self.state == "idle":
                                self._mic_note("Your mic works again.", error=False)
                    before = (self.state, self._gen, self._asked_to_listen())
                    try:
                        if watch:
                            now = time.monotonic()
                            self._watch_mic(meter, gate, len(data), bool(overflow), now)
                            if self._on_fallback:
                                if self._named_back:
                                    switch = True
                                    break
                                if now >= next_look:
                                    next_look = now + self._look_every
                                    self._look_for_mic()
                        self._hear_block(data, app)
                        self._bad_blocks = 0
                    except Exception as e:
                        self._block_failed(e, app, before)
            except Exception as e:
                # The whole error once per cause while it lasts, not at every try.
                log.error("microphone failed: %s: %s", type(e).__name__, e,
                          exc_info=str(e) != last_error)
                last_error = str(e)
            finally:
                if stream is not None:
                    self._marked(stream.close, me)
            if not self._running or self._run_id != me:
                return
            if switch:
                # His own mic is back (not a failure): reopen on it. The stream is closed,
                # so PortAudio's device list can be read again.
                log.info("mic: %s is back; switching to it", cfg.get("audio", {}).get("device"))
                switching = True
                self._refresh()
                continue
            now = time.monotonic()
            gave_up_at = gave_up_at or now + (self.MIC_GRACE_S if self._mic_worked else
                                              self.MIC_FIRST_S)
            try:
                if now > gave_up_at:
                    pause = min(MIC_RETRY_MAX_S, pause * 2)
                    self._say_mic_gone(app, now, last_error)
                time.sleep(pause)
                self._hide_note()                # no blocks come to do it (_step)
            except Exception:
                log.exception("couldn't say the mic is gone")
            self._refresh()

    def _say_mic_gone(self, app, now: float, error: str | None = "") -> None:
        """The mic hasn't come back within MIC_GRACE_S: said in the box, again every
        micwatch.WARN_AGAIN_S while it lasts, never over a command that still runs."""
        if self.state == "listening":            # nothing can be heard: that listen is over
            self._drop_for_other_app(app, "", why="the mic stopped working")
        if self._drop_question(app):
            return                               # "Not confirmed" is up: the note comes next
        if self.state != "idle" or (self._mic_told_at and
                                    now - self._mic_told_at < micwatch.WARN_AGAIN_S):
            return
        self._mic_told_at = now
        log.warning("mic: still not working; trying again every %.0f s at most",
                    MIC_RETRY_MAX_S)
        self._mic_note(micwatch.gone_text(error), seconds=MIC_HELP_S)

    def _drop_question(self, app) -> bool:
        """The mic is gone while a listen waits for this thread: that listen is over. It
        stayed "busy", without the note, and once the mic was back, hours later even, it
        listened without "Hey Jarvis". True when the app has its own note up."""
        with self._state_lock:
            if self.state != "busy" or not self._asked_to_listen():
                return False
            self._follow_request = self._relisten_gen = None
            self.state = "idle"
        log.info("dropped: a question waited for an answer when the mic stopped working")
        self._mic_told_at = 0.0                  # he waits for it: say why
        confirm = bool((getattr(app, "_pending", None) or {}).get("confirm"))
        app.cancel_follow_up()
        return confirm

    def _hear_block(self, data: np.ndarray, app) -> None:
        """One block the mic delivered: echo cancelling, then _step."""
        x = raw = data[:, 0].copy()
        if self.echo is not None:
            self.echo.mic_step(x)             # the raw mic
        if self.aec is not None:
            try:
                x = self.aec.process(x)
                self._raw_block = raw if x is not raw else None
            except Exception:
                log.exception("echo cancelling failed; turning it off")
                self.aec = None
                self._raw_block = None
                if self.loop is not None:
                    self.loop.far = None
        self._step(x, app)

    def _block_failed(self, e: Exception, app, before: tuple) -> None:
        """Processing one block failed (2026-12-25 05:33: MemoryError in the wake model,
        four times in 18 s, counted as a dead mic and nearly turned Jarvis off). The mic is
        fine: skip the block and go on. before: (state, generation, _asked_to_listen())
        when it began."""
        self._bad_blocks += 1
        self._reset_due = True                   # a half-fed wake model starts clean
        now, what = time.monotonic(), type(e).__name__
        if now - self._bad_logged.get(what, -1e9) >= 60:
            self._bad_logged = {**self._bad_logged, what: now}
            log.error("couldn't process a block of sound (the mic is fine); skipped it",
                      exc_info=e)
        # A listen that can't go on: blocks keep failing, or it broke on its way to or from
        # the finish thread ("busy" with nobody to end it). A running command is left alone.
        lost = self.state == "busy" and (
            (self.state, self._gen) != before[:2] or before[2] and not self._asked_to_listen())
        if lost or self.state == "listening" and self._bad_blocks >= BAD_LISTEN_BLOCKS:
            shown = not self._no_box
            try:
                self._cancel_flight("processing the sound failed")
                self._drop_for_other_app(app, "", why="processing the sound failed")
            finally:
                self.state = "idle"
                self._land_flight(app, self._gen)
            if shown:
                self._mic_note("Something went wrong while I listened. Please say it again.")
        elif self.state == "idle" and self._bad_blocks == BAD_NOTE_BLOCKS:
            self._mic_note(f"I can't process what I hear right now ({what}). I'll keep "
                           "trying.")

    def _asked_to_listen(self) -> bool:
        """The finish thread asked this one to listen (an answer, or once more)."""
        return self._follow_request is not None or self._relisten_gen is not None

    def _hide_note(self) -> None:
        """A note whose time is up goes, if nothing else started."""
        if self._hide_at and time.monotonic() >= self._hide_at:
            self._hide_at = 0.0
            if self.state == "idle":
                self.overlay.hide()

    def _step(self, x: np.ndarray, app) -> None:
        """One mic block (after echo cancelling), on the listener thread. Requests from
        the finish thread are carried out here, so the live recogniser and the wake
        models' state are only ever touched by this one thread (sherpa-onnx isn't
        thread-safe; a model reset from another thread could break a block mid-way)."""
        self._hide_note()                        # a note after a question: its time is up
        if self._reset_due:
            self._reset_due = False
            self._reset_wake()
            self._stock_recent.clear()
            self._ring.clear()
        if self._relisten_gen is not None:
            gen, self._relisten_gen = self._relisten_gen, None
            if gen == self._gen:
                self._listen_again(app)
        if self._follow_request is not None:
            # Listen for the answer to Jarvis's question, unless a second "Hey Jarvis"
            # started something new meanwhile.
            req, self._follow_request = self._follow_request, None
            gen, question = req if isinstance(req, tuple) else (self._gen, req)
            if gen == self._gen:
                self._begin(self._wake_voice, self._wake_s, prompt=question)
        if self._after_due and self.state == "idle":
            self._after_open(app, time.monotonic())
        if self._busy_sound and self.state != "busy":
            self._replay_busy_sound()
        if self.control is not None and self.state == "idle":
            self.control.step(x)                 # control mode: always listening
        elif self.state == "idle":
            self._idle_step(x)
            if self._after is not None and self.state == "idle":
                self._after_step(x, app, time.monotonic())
        elif self.state == "listening":
            self._listen_step(x, app)
        else:
            self._busy_step(x, app)
        if self.idle_stop is not None and self.state == "idle":
            self._hear_idle_stop(x)

    # ---- "undo" / "try again" without "Hey Jarvis" (jarvis.listen_after) ---------------

    _after = None            # the sentences heard since a command that did something
    _after_due = False       # set when such a command is over

    def _after_open(self, app, now: float) -> None:
        self._after_due = False
        self._after = listen_after.Sentences(now, BLOCK / RATE)
        self.vad.reset()
        kept = list(self._busy_sound or ())  # what he said while the box still showed
        for i, (x, _) in enumerate(kept):
            if self._after is not None:
                self._after_step(x, app, now - (len(kept) - 1 - i) * BLOCK / RATE)

    def _after_step(self, x: np.ndarray, app, now: float) -> None:
        w, pcs = self._after, self.pc_sound
        if w.over(now):
            return                           # kept: a sentence from it may still be in hearing
        if self.control is not None or self._watching or \
                (hasattr(pcs, "mic_taken") and pcs.mic_taken()) or (hasattr(pcs, "call_app") and pcs.call_app()):
            self._after = None               # he is talking to someone else
            return
        self.vad.accept_waveform(x)
        speaking = self.vad.is_speech_detected()
        while not self.vad.empty():
            self.vad.pop()
        got = w.step(x, speaking, now, bool(pcs.playing()))
        if got is None:
            return
        audio, spoke, playing, began = got
        pc = listen_after.pc_played(self.loop, began, now, playing)
        if pc is None:
            log.debug("after a command: what the PC played can't be checked")
            return
        if pc:                               # a film may say "try again": only a voice over the PC's sound counts
            end = spoke - float(self.stt.get("min_silence", 0.5)) + 0.1
            room = self.echo.room_check(end) if self.echo is not None else None
            if room is None or room["verdict"] != "voice":
                log.debug("after a command: not clearly a voice over the PC's sound")
                return
        threading.Thread(target=self._after_hear, args=(w, app, audio, pc), daemon=True, name="after").start()

    def _after_hear(self, w, app, audio: np.ndarray, pc=()) -> None:
        try:
            got = listen_after.hear(self, app, audio, RATE, pc)
        except Exception:
            log.exception("couldn't hear what came after the command")
            return
        if got is None:
            return
        with self._state_lock:
            if self._after is not w or self.state != "idle":
                return                       # "Hey Jarvis" or another of these came first
            self._after, self._stop_stream, self.state = None, None, "busy"
            self._finisher, gen = threading.current_thread(), self._gen
        log.info("after a command, without \"Hey Jarvis\": %r", got[0])
        again_after = False
        try:
            self._mark_flight(app, gen)      # "terminate" stops it from now on
            again_after = app.handle(got[0], {"alt": got[1], "strong": True, "gen": gen})
        except Exception:
            log.exception("failed to run %r", got[0])
            self._land_flight(app, gen)
        finally:
            with self._state_lock:
                if gen == self._gen:         # else a second "Hey Jarvis" owns the listener
                    self._after_due = again_after is True
                    self._hand_back(app, gen)

    def _hand_back(self, app, gen: int) -> None:
        """A command is over (under _state_lock, on its own thread): listen for the answer
        to what it asked, else idle."""
        # The wake models are reset on the listener thread (_step): it may be
        # scoring them right now.
        self._reset_due = True
        question = getattr(app, "follow_up", None)
        if question and self._running:
            app.follow_up = None
            # Not self._begin() here: this is the "finish" thread, and _begin
            # creates a stream on the live recogniser while the listener
            # thread may be decoding with it (the stop-word ear). sherpa-onnx
            # isn't thread-safe: that crashed Jarvis on 2026-11-17 right after
            # "Which andre ginge video?". The listener thread picks this up
            # on its next block.
            self._follow_request = (gen, question)
        else:
            self.state = "idle"

    def _reset_wake(self, stock: bool = True) -> None:
        """Clear both wake models' memory of the last seconds. The trained model was
        never reset (review 2026-11-17): after a command it still held the old "Hey
        Jarvis", could fire again on it, and the learner stored those fading windows as
        "not Hey Jarvis". stock False: the stock model goes on (_second_look ends it)."""
        self._look = 0
        if stock:
            self.wake.reset()
        if self.personal is not None:
            try:
                self.personal.reset()
            except Exception:
                log.debug("couldn't reset the personal wake model", exc_info=True)
        self._observe_after = time.monotonic() + 2.0

    def _floor_gates(self, p) -> None:
        """Retraining may pick a looser stock gate; never below wake.min_gate (0.03):
        the owner minds false wakes more than an occasional repeat (rule 25; all four
        false wakes on 2026-11-17 17:14-17:17 had stock exactly 0.02)."""
        floor = float(self.cfg["wake"].get("min_gate", 0.03))
        p.gate = max(p.gate, floor)
        p.play_gate = max(p.play_gate, floor)

    def _log_personal(self, how: str) -> None:
        p = self.personal
        log.info("personal wake word %s (trigger %.3f, stock gate %.3f, %.3f while sound "
                 "plays)", how, p.threshold, p.gate, p.play_gate)

    def _check_model_file(self, now: float) -> None:
        """Pick up a retrained personal model (jarvis.wakelearn) without a restart. Loaded
        on a side thread (it takes ~0.3 s), swapped in here so the mic loop never waits."""
        if self._next_personal is not None:
            self._floor_gates(self._next_personal)
            self.personal, self._next_personal = self._next_personal, None
            self._log_personal("reloaded")
            return
        if now - self._model_checked < 30:
            return
        self._model_checked = now
        from .wakeword import MODEL_FILE, PersonalWake
        try:
            mtime = MODEL_FILE.stat().st_mtime
        except OSError:
            return
        if mtime == self._model_mtime:
            return
        self._model_mtime = mtime

        def load() -> None:
            try:
                self._next_personal = PersonalWake()
            except Exception:
                log.exception("couldn't reload the personal wake word")
        threading.Thread(target=load, daemon=True, name="wake-reload").start()

    def _check_stop(self, now: float) -> None:
        """The owner's "terminate", from the features the personal wake model just made
        (while a command runs: _busy_step; it also stops a dictation)."""
        if self.stop_model is None or self.on_stop is None or self.personal is None:
            return
        s = self.stop_model.score(self.personal.last)
        if s < self.stop_model.threshold or now - self._stop_at < 1.5:
            return
        self._stop_at = now
        log.info("stop word caught by the personal model (%.3f)", s)
        self._cancel_flight("terminate")         # a command still being heard: drop it
        try:
            self.on_stop()
        except Exception:
            log.exception("the stop word failed")

    def _hear_idle_stop(self, x: np.ndarray) -> None:
        """A countdown box says "Say terminate to keep it on" while Jarvis is idle
        (jarvis.whenends, 2026-12-25): both stop ears listen then too (a design rule)."""
        callback = self.idle_stop
        pcs = getattr(self, "pc_sound", None)
        if callback is None or (hasattr(pcs, "mic_taken") and pcs.mic_taken()):
            return                              # dictating elsewhere (a design rule)
        heard = (self.stop_model is not None and self.personal is not None
                 and self.stop_model.score(self.personal.last) >= self.stop_model.threshold)
        if not heard:
            if self._idle_ear[0] is not callback:
                self._idle_ear = (callback, self._stop_ear().stream())
            heard = self._stop_ear().heard(self._idle_ear[1], x, self.idle_stop_words)
        if heard:
            log.info("stop word heard during the countdown")
            self.idle_stop, self._idle_ear = None, (None, None)
            callback()

    last_speech_at = 0.0         # when speech_watch last heard speech (monotonic)
    _watching = False

    def speech_watch(self, on: bool) -> None:
        """Watch the mic for speech while idle, e.g. during a Wispr Flow dictation, so
        Jarvis can tell when the owner has gone quiet (jarvis.wispr). Sets
        last_speech_at; wake words stay ignored while another app records."""
        self.last_speech_at = 0.0
        # The detector is reset on the listener's own thread (sherpa-onnx isn't
        # thread-safe: a cross-thread call crashed Jarvis on 2026-11-17).
        self._watch_reset = bool(on)
        self._watching = on

    def _watch_speech(self, x: np.ndarray) -> None:
        if not self._watching:
            return
        if getattr(self, "_watch_reset", False):
            self._watch_reset = False
            self.vad.reset()
        self.vad.accept_waveform(x)
        if self.vad.is_speech_detected():
            self.last_speech_at = time.monotonic()
        while not self.vad.empty():
            self.vad.pop()

    def _play_sure(self) -> tuple[float, float]:
        """([wake] play_sure_stock, play_sure_stock_alone): see PLAY_SURE_STOCK."""
        cfg = getattr(self, "cfg", None) or {}
        w = cfg.get("wake", {}) if isinstance(cfg, dict) else {}
        return (float(w.get("play_sure_stock", PLAY_SURE_STOCK)),
                float(w.get("play_sure_stock_alone", PLAY_SURE_STOCK_ALONE)))

    def _idle_step(self, x: np.ndarray) -> None:
        self._ring.append(x)
        if self._look:                           # the wake it was for led to no listen
            self._look = 0
            self.wake.reset()
        self._watch_speech(x)
        score = self.wake.predict(x).get(self.wake_name, 0.0)
        now = time.monotonic()
        if self.personal is not None:
            self._check_model_file(now)
        mine = self.personal.score(x) if self.personal is not None else 0.0
        self._stock_recent.append(score)
        recent = max(self._stock_recent)
        playing = self.pc_sound.playing()
        taken = self.pc_sound.mic_taken() if hasattr(self.pc_sound, "mic_taken") else None
        # Wake on the stock model, or on the owner's own model while the stock one also
        # reacts a little. The levels come from held-out tests (wakeword.calibrate):
        # 2026-11-17 the personal model alone fired on the owner's own talk, and the
        # stock check collapsed under a video, so while sound plays it looks at the
        # stock model's best over the last ~0.5 s with its own (lower) gate.
        by_stock = score >= self.threshold
        by_mine = False
        if self.personal is not None:
            gate, seen = ((self.personal.play_gate, recent) if playing
                          else (self.personal.gate, score))
            by_mine = mine >= self.personal.threshold and seen >= gate
            if self.learner is not None and now >= self._observe_after:
                self.learner.observe(self.personal.last, mine, score, recent,
                                     self.personal.threshold, mic_taken=bool(taken),
                                     playing=bool(playing))
        # Over music his model scores lower and the stock one goes flat (PLAY_TRIGGER).
        by_music = bool(playing and self.personal is not None and not by_stock and
                        not by_mine and mine >= PLAY_TRIGGER)
        if not (by_stock or by_mine or by_music):
            self._note_near(now, score, mine)
            return
        if now - self._last_wake < DEBOUNCE_S:
            return
        if by_music and (taken or self.echo is None):
            return                       # no sound check to lean on, or another app's mic
        self._last_wake = now
        away = getattr(self._app, "is_away", None)
        if away is not None and away():
            # "I'm leaving" (jarvis.routines, design note): away mode ignores "Hey
            # Jarvis" until his own key press or click (the voice check is off, rule 3).
            log.info("wake ignored: away mode")
            return
        if by_mine and not by_stock:
            log.info("wake word caught by the personal model (%.3f; stock %.2f, best "
                     "recent %.2f)", mine, score, recent)
        if by_music:
            log.info("maybe the wake word over the PC's sound (his model %.3f, stock "
                     "%.2f): checking", mine, score)
        # The stock model goes on for a second look (LOOK_STOCK): only his model fired, no
        # PC sound at all. An open or "echo" sound check ends it below.
        look = bool(by_mine and not by_stock and recent < UNSURE_STOCK and not playing
                    and self.control is None)
        self._reset_wake(stock=not look)
        self._look = LOOK_BLOCKS if look else 0
        self._stock_recent.clear()
        if taken:
            # The owner is talking to another app (Wispr Flow dictation, a call):
            # 2026-11-17 dictating to Claude woke Jarvis four times in three minutes.
            log.info("ignored: %s is recording from the mic", taken)
            if by_stock and now - self._mic_hint_at > 120:
                self._mic_hint_at = now
                self.overlay.message(f"{taken} is using the mic, so I'm not listening "
                                     "until it stops.", status="Jarvis")
                threading.Timer(2.5, lambda: self.overlay.hide()
                                if self.state == "idle" else None).start()
            return
        near = [f"{now - t:.1f} s (his {p:.2f}, stock {s:.2f})" for t, p, s in self._near or ()
                if 1.0 <= now - t <= NEAR_S]       # under 1 s: this wake's own first blocks
        if near:
            log.info("near misses before this wake: %s", ", ".join(near))
            self._near = None                    # said once
        wake_audio = np.concatenate(self._ring)
        self._wake_clip = wake_audio
        with self._voice_lock:            # an old finish thread may be scoring a command
            v = self.voice.score_wake(wake_audio)
        verdict, excess = self.echo.judge() if self.echo is not None else ("unknown", 0.0)
        if self._look and verdict != "voice":
            self._look = 0
            self.wake.reset()
        log.info("wake %.2f, voice %.2f, PC sound check: %s (%.1fx)%s", score, v, verdict,
                 min(excess, 99.0), ", PC playing sound" if playing else "")
        # The frame-by-frame check (design note: "it is catching a lot of it
        # automatically from the video itself", while his shouted "Hey Jarvis" over a
        # video was dropped). The check above compares whole seconds and said "voice"
        # for the video's own lines (8-25x); the voice floor dropped his shouts (0.2-0.5).
        room = self.echo.room_check() if (self.echo is not None and playing) else None
        if room is not None:
            log.info("PC sound check, frame by frame: %s (%d frames over the PC's sound, "
                     "r %.2f, delay %d ms, PC at the mic %.1f vs his voice %s, %s)",
                     room["verdict"], room["above"], room["r"], room["lag_ms"],
                     room["pc_level"], room["voice_level"], room["device"])
        if playing and self.aec is not None and hasattr(self.aec, "status"):
            log.info("echo cancelling: %s", self.aec.status())   # to tune it from real use
        heard_voice = room is not None and room["verdict"] == "voice"
        # Loud sound: these checks hear the raw mic, where a song 10 dB over him hides his
        # voice, while the cleaned mic still has it (his model at its own trigger). Then
        # the strict Whisper check of the wake clip decides, not them (2026-11-18 ~17:30:
        # "catch 'Hey Jarvis' when a song or something is playing at a loud volume").
        whisper_decides = bool(playing and not by_stock and not heard_voice and
                               self.personal is not None and
                               mine >= self.personal.threshold)
        if whisper_decides:
            log.info("loud PC sound (%s): his model %.3f on the cleaned mic, so the "
                     "check of the wake clip decides",
                     room["verdict"] if room is not None else verdict, mine)
        if by_music and not heard_voice and not whisper_decides:
            # The lower bar needs a voice in the room over the PC's sound: the song's or
            # the video's own voices never get past it.
            log.info("ignored: no voice in the room over the PC's sound (%s)",
                     room["verdict"] if room is not None else "no check")
            if self.learner is not None:
                self.learner.mark_wake()
            return
        if room is not None and room["verdict"] == "pc" and not by_stock and \
                not whisper_decides:
            # The video's own voice set off the personal model: nothing in the mic was
            # louder than the PC's sound (stock model 0.03-0.04 at 22:17-22:19).
            log.info("ignored: the PC's own sound (frame by frame)")
            if self.learner is not None:
                self.learner.mark_wake()
            return
        if heard_voice:
            verdict = "voice"
        if verdict == "echo" and not whisper_decides:
            # The mic heard nothing the speakers didn't play: the video / song itself
            # (2026-11-17: 13 false pauses in 5 minutes from a show's dialogue).
            log.info("ignored: the PC's own sound")
            if self.learner is not None:
                self.learner.mark_wake()
            return
        # While sound plays, the voice floor applies unless the sound check heard a real
        # voice in the room. (Skipping it for every personal-model wake let the video's
        # voices pause the video, 2026-11-17 18:00.)
        # A voice the PC didn't play, heard frame by frame, is the owner calling over the
        # video (voice id is off, rule 3): his shouts scored 0.2-0.5 there (21:58-21:59).
        if not heard_voice and not whisper_decides and not self.voice.wake_is_plausible(
                v, pc_playing=playing, by_personal=by_mine and verdict == "voice"):
            log.info("ignored: wake word from another voice")
            if self.learner is not None:
                self.learner.mark_wake()
            return
        # Confident it was the owner: the stock model was sure, or his voice matched.
        strong = score >= 0.5 or v >= 0.6
        # A video or song plays: a wake not strong over its sound (PLAY_SURE_STOCK) is
        # checked like an unsure wake and needs a yes (design note, false wakes from
        # YouTube / Netflix / Spotify). Nothing changes while no media plays.
        media = bool(playing and self.pc_sound.media_playing())
        # In control mode "Hey Jarvis" counts over any other sound too (a call, a DJ program), checked as strictly as
        # over a video: until 24 Dec 2026 only "pause" and "shut down" counted there.
        over = media or bool(playing and self.control is not None)
        sure_stock, sure_alone = self._play_sure()
        play_check = over and not strong_over_sound(
            score, mine, self.personal.threshold if self.personal is not None else None,
            sure_stock, sure_alone)
        # Only his trained model fired and the stock one barely moved: as likely talk as
        # "Hey Jarvis" (design note: "talking amongst each other ... it's
        # still picking it up a few times and then writing some words"; those wakes had
        # stock 0.03 and personal 0.96-1.0, like half his real ones). No words in the
        # box and no "Didn't catch that" until the words turn out to be a request.
        unsure = by_music or whisper_decides or (by_mine and not by_stock and
                                                 recent < UNSURE_STOCK)
        # Only the stock model, barely, and his own model says no (design note
        # 11:21: "It again caught a false wake": talk at stock 0.31, his model 0.006):
        # checked and gated like an unsure wake.
        soft = is_soft_wake(score, mine, by_stock, unsure, self.personal is not None)
        if soft:
            log.info("soft wake: only the stock model (%.2f), the trained one %.2f", score,
                     mine)
        if play_check and not (unsure or soft):
            log.info("wake while media plays, not strong over its sound (stock %.2f, his "
                     "model %.3f): checking", score, mine)
        self._unsure, self._soft = unsure or soft or play_check, soft
        # Media plays: the check of the wake clip is strict, Whisper's "Hey ..." doesn't
        # count for a soft wake (a video's "Hey ..." line passed that way).
        self._play_wake = over
        self._his_sure = bool(self.personal is not None and mine >= self.personal.threshold
                              and verdict != "echo"
                              and not (room is not None and room["verdict"] == "pc")
                              # A video's "Hey guys" passed when nothing could tell whose
                              # voice it was (2026-12-25; strict while media plays, 13 Dec).
                              and (not playing or heard_voice))
        self._wake_meta = {"stock": round(float(score), 3), "personal": round(float(mine), 3),
                           "voice": round(float(v), 3), "echo": verdict, "strong": strong,
                           "unsure": self._unsure, "pc_playing": bool(playing),
                           "room": room["verdict"] if room is not None else None}
        if soft:
            self._wake_meta["soft"] = True
        if play_check:
            self._wake_meta["play_check"] = True
        if by_music or whisper_decides or (over and self._unsure):
            # Past the usual checks only on the strength of the check of the wake clip:
            # no answer in time is a no (a video's line must never run as a command).
            # Every unsure wake while media plays, too (2026-12-13).
            self._wake_meta["needs_yes"] = True
        event = self.learner.woke(strong=strong) if self.learner is not None else None
        duck = getattr(self._app, "duck_for_wake", None)
        on_media = self.cfg["wake"].get("on_media", "duck") if getattr(self, "cfg", None) \
            else "duck"
        if self.control is not None:
            on_media = "duck"         # control mode: it only means "the next words are mine"
        if by_music or whisper_decides or (self._unsure and over):
            # His talk over music scores this high too (his model is 0.5+ on everyday
            # talk all day), and the new echo cancelling lets a video's word through now
            # and then: an unsure wake turns the music down only once the check hears
            # "Jarvis" (_check_wake), so talk or a video's line never dips it.
            if media and duck is not None and on_media == "duck":
                self._on_wake_yes = lambda: duck(strong)
            elif media and on_media != "duck":
                return                    # "pause" mode would pause on an unchecked wake
            self._begin(v, len(wake_audio) / RATE,
                        quiet=True if (by_music or whisper_decides) else verdict != "voice")
            return
        if playing and self.pc_sound.media_playing() and duck is not None and \
                on_media == "duck":
            # Turn it down at once and listen (2026-11-17 19:03: pausing at once made
            # every false wake a stopped video, and the owner's own talk can set the
            # trained wake model off). The words decide: "pause" pauses, another request
            # runs, nothing said after a sure wake pauses (jarvis.app).
            log.info("wake word while a media app plays: turning it down to listen")
            duck(strong)
            # The box shows at once when the sound check heard a voice in the room over
            # the PC's sound (design note: "I said 'Hey Jarvis' and it didn't
            # turn on": it listened with no box and he said it three more times). Hidden
            # only when that's unknown; the PC's own voices never get here ("echo").
            self._begin(v, len(wake_audio) / RATE, quiet=verdict != "voice")
            return
        if playing and self.pc_sound.media_playing():
            # "Hey Jarvis" while a video or song plays = pause, at once. Waiting for the
            # words failed: over the video, "pause the video" was heard as "How was the
            # pretty account?" (2026-11-17). (wake.on_media = "pause")
            log.info("wake word while a media app plays: pausing")
            self._reset_wake()
            self._ring.clear()
            pause = getattr(self._app, "pause_from_wake", None)
            if pause:
                self.state = "busy"
                self._stop_stream = None
                threading.Thread(target=self._pause_then_idle, args=(pause, event),
                                 daemon=True, name="pause").start()
            return
        self._begin(v, len(wake_audio) / RATE, pause_only=playing and not over,
                    quiet=over and verdict != "voice")

    def _note_near(self, now: float, stock: float, mine: float) -> None:
        """A block that nearly woke Jarvis; blocks under 1 s apart are one near miss."""
        if mine < NEAR_HIS and stock < NEAR_STOCK:
            return
        if self._near is None:
            self._near = deque(maxlen=NEAR_KEEP)
        if self._near and now - self._near[-1][0] < 1.0:
            _, m, s = self._near.pop()
            mine, stock = max(mine, m), max(stock, s)
        self._near.append((now, mine, stock))

    def _pause_then_idle(self, pause, event=None) -> None:
        try:
            pause()
        except Exception:
            log.exception("pause on wake failed")
        finally:
            self.state = "idle"
        if event is not None:
            self._judge_pause(event)

    def _judge_pause(self, event: dict) -> None:
        """For learning: a pause that stuck was a real "Hey Jarvis"; a video playing
        again within 8 s means the owner undid a false one. If the pause didn't stop the
        sound at all, nothing can be told."""
        try:
            time.sleep(1.5)
            if self.pc_sound.media_playing():
                self.learner.outcome(None, event)
                return
            time.sleep(6.5)
            woke_again = any(w > event["t"] for w in list(self.learner._wakes))
            label = "pos" if woke_again or not self.pc_sound.media_playing() else "neg"
            if label == "pos" and not event.get("strong"):
                label = None                # a pause that stuck proves little on its own
            self.learner.outcome(label, event)
        except Exception:
            log.debug("couldn't judge the pause", exc_info=True)

    def _begin(self, wake_voice: float, wake_s: float, prompt: str | None = None,
               pause_only: bool = False, quiet: bool = False) -> None:
        """prompt: Jarvis just asked this, so this is a follow-up with no wake word.
        pause_only: the PC is playing sound, so listen without the box and act only on
        "pause / stop" or "shut down" (owner's rule, 2026-11-17).
        quiet: a video was turned down to listen; no box until the words are known (a
        false wake is then only the dip), but any request counts."""
        self._after, self._after_due = None, False   # a new listen ends the wait for "undo"
        if self.control is not None:
            # Not "busy" from the command that opened the mode (a second "Hey Jarvis" while
            # its note shows): step() hands control mode the sound only when idle.
            self.state = "idle"
            self.control.woke(wake_voice, wake_s, pause_only, quiet)
            return
        self._wake_voice, self._wake_s = wake_voice, wake_s
        self._input_stop = False                 # a click before this listen doesn't count
        self._hide_at = 0.0                      # this listen owns the box now
        self._follow = prompt is not None
        if self._follow:
            self._unsure = False                 # an answer to Jarvis's question: show it
            self._wake_clip = None
        self._pause_only = pause_only
        self._no_box = pause_only or (quiet and prompt is None)
        self._audio: list[np.ndarray] = []
        self._raw_audio: list[np.ndarray] = []   # before echo cancelling, for the voice log
        self._aec_used = False
        self._stream = self._stop_ear().stream()         # the stop word, while he talks
        self.vad.reset()
        self._t0 = time.monotonic()
        # Its timing marks (jarvis.timing), None when off. again: right after another
        # listen or command was started over.
        self._way = realtime.choose()            # the usual way, or the faster one
        self._times = timing.begin(self._follow, again=self._gen != self._times_gen,
                                   way=self._way)
        self._times_gen = self._gen
        self._speech_at: int | None = None     # sample index where speech started
        self._quiet_since: float | None = None
        self._partial = ""
        self._stop_stream = None
        self.state = "listening"
        self._open_live()                        # connects while he says the command
        self._check_wake()                       # an unsure wake: did it say "Jarvis"?
        self._start_early()
        # An unsure wake shows no box until the check hears "Hey Jarvis" (owner
        # 2026-11-18 11:14: talk and a song's "yeah yeah" opened it 3 times in 15 min);
        # _wake_gate shows it then, or drops the listen on a clear "no".
        self._box_held = self._wake_check is not None and not self._no_box
        if self._box_held:
            self._no_box = True
        if not pause_only:
            if not self._no_box:
                self.overlay.listening(prompt)
            prefetch = getattr(self._app, "prefetch_context", None)
            if prefetch:
                prefetch()                       # open tabs, read while the owner talks

    def _check_wake(self, app=None) -> None:
        """An unsure wake (only his trained model fired): did he say "Hey Jarvis"? The
        clip that woke Jarvis (~1.7 s) is heard on two threads while he says the command
        (design note: two "close the current tab" commands were dropped as
        unsure; the stock model scores his voice 0.01-0.1, so most real wakes were unsure):
        local Whisper with no hint ("Jarvis" anywhere counts) and ElevenLabs in English
        with "Jarvis" as a hint (only "Hey Jarvis" or "Jarvis" alone counts: the hint put
        "Jarvis" into "Open the windows to..."). See wake_heard_ok. Not in dry runs, while
        only "pause" counts or another app has the mic; a failure leaves it unsure."""
        self._wake_check = None
        on_yes, self._on_wake_yes = getattr(self, "_on_wake_yes", None), None
        if not self._unsure or self._pause_only:
            return
        app = app if app is not None else self._app
        clip = self._wake_clip
        # The loose "Hey ..." rule only while no media played at the wake (2026-12-13).
        loose = bool(getattr(self, "_soft", False)) and not getattr(self, "_play_wake", False)
        his_sure = self._his_sure
        if clip is None or getattr(app, "dry_run", False):
            return
        pcs = getattr(self, "pc_sound", None)
        if hasattr(pcs, "mic_taken") and pcs.mic_taken():
            return
        sc, wh = getattr(app, "scribe", None), getattr(app, "whisper", None)
        whisper_up = wh is not None and getattr(wh, "ready", False) and \
            hasattr(wh, "transcribe")
        scribe_up = sc is not None and hasattr(sc, "transcribe")
        if not (whisper_up or scribe_up):
            return
        # Design note (rule 58: a paid check must be worth its price): local Whisper
        # first; ElevenLabs only when Whisper's hearing is a "maybe" (jarvis.wakecheck,
        # rule (b): keeps 129 of his 131 real wakes, pays for 997 of 1,424 false ones,
        # ~Rs 186 -> ~128 a month) or Whisper is off (a game, rule 31) or failed.
        # Trimming the clip and dropping the "Jarvis" keyterm both lost real wakes.
        from . import wakecheck
        done, box = threading.Event(), {}
        audio = np.asarray(clip, np.float32).copy()

        def yes(name: str, text: str) -> None:
            if "ok" in box:
                return
            box["ok"] = f"{name}: {text}"
            if on_yes is not None:
                try:
                    on_yes()                  # a wake over music: turn it down now
                except Exception:
                    log.exception("turning the music down after the check")

        def run() -> None:
            try:
                w_text, w_ok = None, False
                if whisper_up:
                    try:
                        w_text = str(wh.transcribe(audio, timeout=WAKE_WHISPER_TIMEOUT_S)
                                     or "").strip()
                        w_ok = True
                        box["whisper"] = w_text
                        if wake_heard_ok("whisper", w_text, loose) or (
                                his_sure and short_hey(w_text)):
                            yes("whisper", w_text)
                    except Exception as e:     # WhisperOff (game), timeout, error
                        box["whisper_error"] = f"{type(e).__name__}: {e}"[:120]
                if "ok" in box:
                    return
                if scribe_up and wakecheck.scribe_needed(w_text, w_ok, {"soft": loose}):
                    try:
                        t = str(sc.transcribe(wakecheck.trim_for_scribe(audio, RATE),
                                              wakecheck.scribe_keyterms(), language="en")
                                or "").strip()
                        box["scribe"] = t
                        if wake_heard_ok("scribe", t, loose):
                            yes("scribe", t)
                    except Exception as e:
                        box["scribe_error"] = f"{type(e).__name__}: {e}"[:120]
                elif w_ok:
                    log.info("wake check: Whisper says no (%r), ElevenLabs not asked", w_text)
            finally:
                done.set()

        threading.Thread(target=run, daemon=True, name="wake-check").start()
        self._wake_check = (done, box)

    @staticmethod
    def _settle_wake(wake_meta: dict, check, wait_s: float = WAKE_CHECK_WAIT_S) -> None:
        """An unsure wake becomes sure when its check heard "Jarvis" (in place)."""
        if not wake_meta.get("unsure") or check is None:
            return
        done, box = check
        done.wait(wait_s)                  # usually done: it started at the wake
        if box.get("ok"):
            wake_meta["unsure"] = False
            wake_meta["wake_heard"] = box["ok"]
            log.info("unsure wake confirmed: the wake clip says %r", box["ok"])
        else:
            if done.is_set() and unchecked_near_wake(box, wake_meta):
                wake_meta["needs_yes"] = False     # no cloud to say yes: unsure, not a no
            elif done.is_set() and any(k in box for k in ("whisper", "scribe")):
                wake_meta["not_jarvis"] = True     # every hearing answered: no "Jarvis"
            heard = "; ".join(f"{k}: {box.get(k, box.get(k + '_error'))}"
                              for k in ("whisper", "scribe")
                              if k in box or k + "_error" in box)
            wake_meta["wake_heard"] = heard or "no answer in time"
            log.info("unsure wake stays unsure: the wake clip says %r",
                     wake_meta["wake_heard"])

    # ---- the realtime cloud hearing (jarvis.scribe.LiveCall) ---------------------------

    def _open_live(self) -> None:
        """Scribe v3 Live for this listen: the socket opens now, on its own thread (~0.4
        s, while he talks); audio goes only from the start of speech (_feed_live), so a
        wake with nothing said sends nothing. Not in dry runs, while another app records
        from the mic, while sound plays (pause_only: only "pause" / "shut down" count),
        in batch mode, or without Scribe. Returns at once."""
        self._close_live("a new listen")
        self._committed_at, self._recommits, self._missed = None, 0, False
        self._cid = None
        self._connect_live()

    def _connect_live(self) -> None:
        self._live_fed = False
        if self._pause_only:
            return       # sound plays: only "pause" / "shut down" count; the local hearing does
        app = self._app
        sc = getattr(app, "scribe", None)
        if sc is None or not getattr(sc, "live", False) or getattr(app, "dry_run", False):
            return
        pcs = getattr(self, "pc_sound", None)
        if hasattr(pcs, "mic_taken") and pcs.mic_taken():
            return
        try:
            self._live = sc.open_live(getattr(app, "memory", None))
        except Exception:
            log.exception("cloud hearing: couldn't open the live session")
            self._live = None

    def _feed_live(self, x: np.ndarray) -> None:
        """Once speech has started: everything from its start (the 0.6 s look-back
        included), then each block. Nothing until the speech is loud enough to be kept
        (_finish drops a command whose peak is under QUIET_PEAK: no audio leaves for it)."""
        live = self._live                        # stop() may clear it from another thread
        if live is None or self._wake_held():
            return
        if self._live_fed:
            live.feed(x)
            return
        from .scribe import QUIET_PEAK
        audio = np.concatenate(self._audio)[self._speech_at:]
        if len(audio) and float(np.max(np.abs(audio))) >= QUIET_PEAK:
            live.feed(audio)
            self._live_fed = True

    def _commit_live(self, quiet_s: float | None) -> bool:
        """He has just gone quiet: Scribe's final text is asked for now, while the rest of
        the silence still runs, not after it (2026-12-25; control mode does so since 24 Dec).
        Does he go on (45 of 430 clips), everything is heard anew in one piece, never in
        halves. When he has finished is decided as before. False: he isn't quiet."""
        if not self._way.uses("commit"):
            return quiet_s is not None
        live, here = self._live, len(self._audio) * BLOCK
        # A short word the detector takes for silence counts as going on too.
        spoke = 0.0
        if quiet_s is not None and (self._committed_at is not None or self._missed):
            # Softer than the detector's idea of a word: a last "please" at a tenth of his
            # loudness reached neither hearing (2026-12-25). Twice the background: not music.
            t = timing.last_voiced(np.concatenate(self._audio)[self._speech_at:], RATE,
                                   times=2.0, share=0.03)
            spoke = self._speech_at + (t or 0.0) * RATE
        if self._committed_at is None:
            if quiet_s is None:
                self._missed = False
                return False
            if self._missed and here - spoke < turn.FAST_SILENCE_S * RATE:
                return False                     # that word may still be going on
            self._committed_at = here            # Whisper starts here too (jarvis.early)
            if live is not None and self._live_fed and self._recommits < RECOMMITS:
                live.finish()
            return True
        if quiet_s is not None and spoke <= self._committed_at:
            return True
        self._committed_at, self._missed = None, quiet_s is not None
        if live is not None and live.asked_at is not None:
            if self.voicelog is not None:        # its cost is this command's too
                self._cid = live.command = self._cid or self.voicelog.new_id()
            live.cancel("he went on")
            self._live = None
            self._recommits += 1
            self._connect_live()
            self._feed_live(self._audio[-1])     # all of it so far
        return False

    def _wake_held(self) -> bool:
        """An unsure wake whose check hasn't said yes yet: its audio waits here and goes
        to Scribe only once the check hears "Hey Jarvis" (design note, "start the
        savings thing": false wakes over music streamed to Scribe cost about Rs 3.4 on
        19 Nov). Nothing is lost on a real wake: everything from the start of speech is
        sent at the yes. A check that failed (no network) holds nothing, as before."""
        return bool(self._unsure and not self._follow
                    and getattr(self, "_wake_check", None) is not None)

    def _send_when_sure(self, live, check, audio: np.ndarray) -> None:
        """The words ended before the unsure wake's check did: on its own thread, wait
        for the check (as _settle_wake will), then send the held audio and commit, or
        close the session with nothing sent (nothing billed)."""
        def run() -> None:
            done, box = check
            done.wait(WAKE_CHECK_WAIT_S + 0.5)
            if box.get("ok"):
                live.feed(audio)
                live.finish()
                log.info("cloud hearing: the wake check said yes; sent the held %.1f s",
                         len(audio) / RATE)
            else:
                live.cancel("the wake check heard no Hey Jarvis")
        threading.Thread(target=run, daemon=True, name="scribe-held").start()

    def _close_live(self, why: str) -> None:
        """The listen ended without a command (terminate, a second wake, no speech,
        another app): close the session at once. Never blocks."""
        live, self._live = getattr(self, "_live", None), None
        if live is not None:
            live.cancel(why)
        early, self._early = self._early, None
        if early is not None:
            early.drop_soon(why)                 # an early action is undone, off this thread

    def _end_live(self):
        """The end of speech: the commit goes out now; its answer comes while the local
        hearing works. Returns the session for _finish, or None if nothing was sent."""
        live, self._live = self._live, None
        self._live_held = False
        if live is None:
            return None
        if not self._live_fed:
            if self._wake_held():
                # An unsure wake still being checked: _finish sends the held audio at
                # the check's yes (_send_when_sure), or closes it with nothing sent.
                self._live_held = True
                with self._live_lock:
                    self._live_flight = live         # "terminate" can still drop it
                return live
            live.cancel("nothing was sent")
            return None
        if live.asked_at is not None:
            live.lead_ms = round((time.monotonic() - live.asked_at) * 1000)
        live.finish()
        with self._live_lock:
            self._live_flight = live
        return live

    def _cancel_flight(self, why: str) -> None:
        """A command already committed but still being heard: "terminate" or a second
        "Hey Jarvis" drops its session at once (_finish then goes on without it)."""
        with self._live_lock:
            live, self._live_flight = self._live_flight, None
        if live is not None:
            live.cancel(why)

    def _stop_now(self, app) -> None:
        """The owner said the stop word while giving a command: drop it at once."""
        log.info("stopped by the stop word while listening")     # no words: maybe a password
        self._close_live("terminate")
        if self._follow:
            app.cancel_follow_up()
        self._ended(app, said_nothing=False)
        self.state = "idle"
        self._reset_wake()
        self._ring.clear()
        if not self._no_box:
            self.overlay.message("Stopped.", status="Jarvis")
            threading.Timer(1.2, lambda: self.overlay.hide()
                            if self.state == "idle" else None).start()

    def _drop_for_other_app(self, app, taken: str, why: str | None = None) -> None:
        """Another app started recording while Jarvis listened: the owner is talking to
        it (2026-11-17 23:20:52: a wake, then Wispr Flow dictation two seconds later;
        Jarvis took the dictation as a command, answered it, and kept the video turned
        down for 23 s). Drop it quietly, sound back up. Also when he clicks or types
        (why, 2026-11-18 12:24)."""
        if why:
            log.info("dropped: %s while I listened", why)
        else:
            log.info("dropped: %s started recording from the mic while I listened", taken)
        self._close_live(why or f"{taken} is recording")
        if self._follow:
            app.cancel_follow_up()
        if self.learner is not None:
            self.learner.outcome(None)           # can't tell what that wake was
        self._ended(app, said_nothing=False)
        self.state = "idle"
        self._reset_wake()
        self._ring.clear()
        self.overlay.hide()

    def _second_look(self, stock: float) -> None:
        """One block after an unsure wake (LOOK_STOCK): the stock model now hears it too, so
        the box shows. Only the box: the wake stays unsure until its check says yes."""
        self._look -= 1
        if stock >= LOOK_STOCK:
            self._look = 0
            if self._box_held and self._unsure and not self._pause_only:
                log.info("the stock model hears it too (%.2f): the box shows", stock)
                self._box_held = self._no_box = False
                self.overlay.listening(None)
        if not self._look:
            self.wake.reset()

    _box_held = False        # an unsure wake's box waits for its check (_wake_gate)

    def _wake_gate(self, app) -> str:
        """An unsure wake while its check runs: "wait"; the check heard "Hey Jarvis":
        the wake is sure, the box shows ("sure"); every hearing answered and none heard
        it: dropped quietly, sound back up, and the wake learner gets a likely false wake
        ("drop"). Hearings that failed (no network, a game has the GPU) never drop: the
        wake stays unsure, as before. "" when there is nothing to decide."""
        check = getattr(self, "_wake_check", None)
        if not self._unsure or check is None or not check[0].is_set():
            return ""
        done, box = check
        if box.get("ok"):
            self._unsure = self._soft = False
            self._wake_meta = dict(getattr(self, "_wake_meta", {}), unsure=False,
                                   wake_heard=box["ok"])
            log.info("unsure wake confirmed: the wake clip says %r", box["ok"])
            if self._box_held and not self._pause_only:
                self._box_held = self._no_box = False
                self.overlay.listening(None)
            return "sure"
        heard = {k: box[k] for k in ("whisper", "scribe") if k in box}
        if not heard:
            self._wake_check = None              # nothing heard (errors): stays unsure
            return ""
        meta = getattr(self, "_wake_meta", {})
        heard.update((k, box[k]) for k in ("whisper_error", "scribe_error") if k in box)
        words = "; ".join(f"{k}: {v!r}" for k, v in heard.items())
        if unchecked_near_wake(box, meta):
            log.info("unsure wake stays unsure: his model %.3f and a near sound, the cloud "
                     "check failed (%s)", meta["personal"], words)
            self._wake_check = None
            self._wake_meta = dict(meta, needs_yes=False)
            return ""
        log.info("ignored: the wake clip has no \"Hey Jarvis\" (%s)", words)
        self._close_live("not a wake")
        if self._follow:
            app.cancel_follow_up()
        if self.learner is not None:
            self.learner.outcome("neg?")
        self._ended_later(app, said_nothing=False)
        shown = not self._no_box
        self.state = "idle"
        self._unsure = self._box_held = self._soft = False
        self._wake_check = None
        self._reset_wake()
        self._ring.clear()
        if shown:
            self.overlay.hide()
        return "drop"

    @staticmethod
    def _ended(app, said_nothing: bool) -> None:
        """No command will reach the app from this wake: let it bring a turned-down
        video back up (or pause it, if nothing was said after a sure wake)."""
        ended = getattr(app, "wake_ended", None)
        if ended is not None:
            try:
                ended(said_nothing)
            except Exception:
                log.exception("couldn't end the wake")

    @classmethod
    def _ended_later(cls, app, said_nothing: bool) -> None:
        """_ended on a worker thread, for the mic thread. The app takes what's turned
        down at once (end_duck), so a new wake right after starts its own."""
        if getattr(app, "wake_ended", None) is None:
            return
        threading.Thread(target=cls._ended, args=(app, said_nothing), daemon=True,
                         name="wake-ended").start()

    # ---- the command in flight: from the end of speech until the app has it ------------

    @staticmethod
    def _mark_flight(app, gen: int) -> None:
        """The owner stopped talking: "terminate" from now on stops this command, also
        while it's still being turned into text (app.command_in_flight)."""
        mark = getattr(app, "command_in_flight", None)
        if mark is not None:
            try:
                mark(gen)
            except Exception:
                log.exception("couldn't mark the command in flight")

    @staticmethod
    def _land_flight(app, gen: int) -> None:
        """That command won't reach app.handle (dropped)."""
        land = getattr(app, "command_dropped", None)
        if land is not None:
            try:
                land(gen)
            except Exception:
                log.exception("couldn't end the command's flight")

    _busy_sound = None       # (block, raw block) kept while a command is being heard

    def _keep_busy_sound(self, x: np.ndarray, raw) -> None:
        """What he says while "open control mode" is still being understood must not be
        lost (22 Dec 2026: the next command was gone). Only the last BUSY_KEEP_S;
        _replay_busy_sound hands it to control mode, or drops it."""
        if self._busy_sound is None:
            self._busy_sound = deque(maxlen=int(BUSY_KEEP_S * RATE / BLOCK) + 1)
        self._busy_sound.append((x, raw))

    def _replay_busy_sound(self) -> None:
        """Not busy any more: the kept sound goes into control mode if it opened, else it
        is dropped. On the listener thread, before the current block."""
        kept = list(self._busy_sound)
        self._busy_sound.clear()
        control = self.control
        if control is None or self.state != "idle":
            return
        now_raw = self._raw_block
        try:
            for x, raw in kept:
                self._raw_block = raw
                if self.control is None:
                    break                        # it ended meanwhile
                control.step(x)
        finally:
            self._raw_block = now_raw

    def _busy_step(self, x: np.ndarray, app) -> None:
        """While a heard command is decided, shown and carried out (app.handle runs the
        whole action in this state: the eyes, a dictation...), keep a light ear open for
        the stop word, so "terminate" can still cancel it. Two ears: the owner's trained
        "terminate" (fast, jarvis.stopword) and the speech recogniser's text. A second
        "Hey Jarvis" cancels it and listens for a new command (_second_wake)."""
        self._watch_speech(x)                    # a dictation runs in this state
        self._keep_busy_sound(x, self._raw_block)
        score, mine = self._score_wake_models(x)  # the personal one feeds the stop model
        pcs = getattr(self, "pc_sound", None)
        taken = pcs.mic_taken() if hasattr(pcs, "mic_taken") else None
        if isinstance(taken, str) and taken:
            # He's dictating to another app (Wispr Flow): "terminate" is his words there,
            # not a stop for Jarvis (design note: "it terminates my Whisper
            # Flow also ... that shouldn't happen").
            return
        if self.stop_model is not None and self.personal is not None:
            if self._stop_stream is None:
                self._stop_ring = deque(maxlen=20)        # ~1.6 s, for learning
            if self.personal.last is not None:
                self._stop_ring.append(self.personal.last)
            self._check_stop(time.monotonic())
        if self._second_wake(x, app, score, mine):
            return                               # listening again: a new command
        if self._stop_stream is None:
            self._stop_stream = self._stop_ear().stream()
            self._stop_sent = False
        if self._stop_sent:
            return
        if self._stop_ear().heard(self._stop_stream, x):
            log.info("stop word heard while the command was being carried out")
            self._stop_sent = True
            self._cancel_flight("terminate")     # a command still being heard: drop it
            request = getattr(app, "request_stop", None)
            if request:
                request()
            ring = getattr(self, "_stop_ring", None)
            if self.stop_model is not None and ring:
                # A real "terminate" of his: the trained ear learns from it next time.
                from .stopword import save_live
                save_live(list(ring))

    # ---- a second "Hey Jarvis" ---------------------------------------------------

    def _score_wake_models(self, x: np.ndarray) -> tuple[float, float]:
        """Both wake models on this block, once (listening / busy). Also keeps the last
        ~1.6 s of audio for the voice check of a second "Hey Jarvis"."""
        score = mine = 0.0
        if self.wake is not None:
            score = float(self.wake.predict(x).get(self.wake_name, 0.0))
        if self.personal is not None:
            mine = float(self.personal.score(x))
        for keep, item in ((getattr(self, "_stock_recent", None), score),
                           (getattr(self, "_ring", None), x)):
            if keep is not None:
                keep.append(item)
        return score, mine

    def _second_wake(self, x: np.ndarray, app, score: float, mine: float) -> bool:
        """A second "Hey Jarvis" while a command is being said (listening, also an answer
        to Jarvis's question) or carried out (busy) starts over (design note: "say
        I say hey Jarvis open YouTube, but then I instantly say hey Jarvis open Netflix,
        then it should cancel the open YouTube and open Netflix instead"). Stricter than
        an idle wake, so his own words can't cut his command short (2026-11-17 his
        ordinary talk scored 0.9-1.0 on his trained model with stock 0.03): the stock
        model over its level, or his model over its trigger with the stock model's best
        over the last ~0.5 s at UNSURE_STOCK or more. Never in the first REWAKE_AFTER_S
        after the wake that started this command (the models still hold that "Hey
        Jarvis"), never while another app or Jarvis's own dictation uses the mic, and the
        PC-sound checks of an idle wake apply. Returns True if it started over."""
        if self.wake is None and self.personal is None:
            return False
        busy = self.state != "listening"
        if busy and not (self._finisher is not None and self._finisher.is_alive()):
            return False            # no command running (pause-on-wake, about to go idle)
        recent = max(self._stock_recent) if getattr(self, "_stock_recent", None) else score
        by_stock = score >= self.threshold
        by_mine = (self.personal is not None and mine >= self.personal.threshold
                   and recent >= max(UNSURE_STOCK, getattr(self.personal, "gate", 0.0)))
        if not (by_stock or by_mine):
            return False
        now = time.monotonic()
        if now - self._last_wake < REWAKE_AFTER_S or now - self._rewake_seen_at < DEBOUNCE_S:
            return False
        self._rewake_seen_at = now
        what = (f"while {'carrying out' if busy else 'listening to'} a command; stock "
                f"{score:.2f}, best recent {recent:.2f}, personal {mine:.3f}")

        def ignored(why: str) -> bool:
            log.info("second Hey Jarvis ignored, %s (%s)", why, what)
            if self.learner is not None:
                self.learner.mark_wake()
            return False
        taken = self.pc_sound.mic_taken() if hasattr(self.pc_sound, "mic_taken") else None
        if taken:
            return ignored(f"{taken} is recording from the mic")
        if self._watching:
            return ignored("Jarvis's own dictation is running")
        playing = bool(self.pc_sound.playing())
        verdict, room = "unknown", None
        if self.echo is not None:
            verdict, _ = self.echo.judge()
            room = self.echo.room_check() if playing else None
        heard_voice = room is not None and room.get("verdict") == "voice"
        if room is not None and room.get("verdict") == "pc" and not by_stock:
            return ignored("the PC's own sound (frame by frame)")
        if heard_voice:
            verdict = "voice"
        if verdict == "echo":
            return ignored("the PC's own sound")
        ring = getattr(self, "_ring", None)
        wake_audio = np.concatenate(list(ring)) if ring else x
        with self._voice_lock:            # a finish thread may be scoring the command
            v = float(self.voice.score_wake(wake_audio))
        if not heard_voice and not self.voice.wake_is_plausible(
                v, pc_playing=playing, by_personal=by_mine and verdict == "voice"):
            return ignored(f"another voice ({v:.2f})")

        strong = recent >= 0.5 or v >= 0.6
        log.info("second Hey Jarvis: starting over (%s; voice %.2f, %s%s)", what, v, verdict,
                 ", PC playing sound" if playing else "")
        if self.learner is not None:
            self.learner.outcome(None)    # what the first wake was can't be told now
            self.learner.mark_wake()
        self._wake_clip = wake_audio
        self._unsure = self._soft = False  # by the rule above it isn't an unsure wake
        self._wake_meta = {"stock": round(score, 3), "personal": round(mine, 3),
                           "voice": round(v, 3), "echo": verdict, "strong": strong,
                           "unsure": False, "again": True}
        ducked = self._start_over(app, busy, strong, playing)
        # A voice in the room over the PC's sound: the box at once (design note).
        self._begin(v, len(wake_audio) / RATE, pause_only=playing and not ducked,
                    quiet=ducked and verdict != "voice")
        if self._no_box:
            self.overlay.hide()           # the old command's box; this listen shows none
        return True

    def _start_over(self, app, busy: bool, strong: bool, playing: bool) -> bool:
        """The bookkeeping of starting a command over: a new generation (the old finish
        thread then leaves everything alone), the app cancels what hasn't run yet and
        drops its question, and the wake models forget this "Hey Jarvis". A video that
        was turned down stays down; one playing now is turned down to listen. Returns
        whether the sound is turned down."""
        self._close_live("a second Hey Jarvis")
        self._cancel_flight("a second Hey Jarvis")
        with self._state_lock:            # vs an old finish thread's last state change
            self._gen += 1
            gen = self._gen
        self._last_wake = time.monotonic()
        ducked = False
        restart = getattr(app, "restart_for_wake", None)
        if restart is not None:
            try:
                ducked = bool(restart(gen))
            except Exception:
                log.exception("couldn't start the command over")
        else:                             # an app without it: the old ways
            if busy and getattr(app, "request_stop", None) is not None:
                app.request_stop()
            if self._follow and getattr(app, "cancel_follow_up", None) is not None:
                app.cancel_follow_up()
        duck = getattr(app, "duck_for_wake", None)
        on_media = getattr(self, "cfg", {}).get("wake", {}).get("on_media", "duck")
        if duck is not None and (ducked or (playing and self.pc_sound.media_playing()
                                            and on_media == "duck")):
            duck(strong)                  # already down: just remembers it was surely him
            ducked = True
        self._reset_due = False
        self._reset_wake()
        self._stock_recent.clear()
        return ducked

    def _listen_again(self, app) -> None:
        """The words ended with "Hey Jarvis" (_finish): as if he had only just said it,
        listen for the command from scratch with the same wake details."""
        log.info("the words ended with \"Hey Jarvis\": listening for the command again")
        playing = bool(self.pc_sound.playing())
        ducked = self._start_over(app, busy=False, strong=bool(self._wake_meta.get("strong")),
                                  playing=playing)
        self._begin(self._wake_voice, self._wake_s, pause_only=playing and not ducked,
                    quiet=ducked)
        if self._no_box:
            self.overlay.hide()

    def stop_for_input(self) -> None:
        """He clicked or pressed a key while Jarvis listened (jarvis.inputwatch, owner
        2026-11-18 12:24): the mic thread drops the listen at its next block."""
        self._input_stop = True

    def _listen_step(self, x: np.ndarray, app) -> None:
        taken = self.pc_sound.mic_taken() if hasattr(self.pc_sound, "mic_taken") else None
        if taken:
            self._drop_for_other_app(app, taken)
            return
        if self._input_stop:
            self._input_stop = False
            self._drop_for_other_app(app, "the mouse or keyboard", why="he used the PC")
            return
        if self._wake_gate(app) == "drop":
            return
        score, mine = self._score_wake_models(x)
        if self._look:
            self._second_look(score)             # still this wake's own sound: never a second wake
        elif self._second_wake(x, app, score, mine):
            return                               # started over: this block ends "Jarvis"
        self._audio.append(x)
        raw_audio = getattr(self, "_raw_audio", None)
        if raw_audio is not None:
            raw_block = self._raw_block
            self._aec_used = self._aec_used or raw_block is not None
            raw_audio.append(x if raw_block is None else raw_block)
        if not self._no_box:
            self.overlay.level(float(np.sqrt(np.mean(x * x))) * 12)

        self.vad.accept_waveform(x)
        speaking = self.vad.is_speech_detected()
        while not self.vad.empty():
            self.vad.pop()                       # we keep our own copy of the audio
        if speaking:
            if self._speech_at is None:
                self._speech_at = max(0, len(self._audio) * BLOCK - int(0.6 * RATE))
                self._mark("speech")
            self._quiet_since = None
        elif self._speech_at is not None and self._quiet_since is None:
            self._quiet_since = time.monotonic()
            self._mark("speech_end", last=True, at=self._quiet_since -
                       float(self.stt.get("min_silence", 0.5)))
        if self._live is not None and self._speech_at is not None:
            self._feed_live(x)                   # only queues: never waits on the network

        live = self._live
        # A title is no stop word ("play Terminator 2"); without live words it can't be told.
        if self._stop_ear().heard(self._stream, x) and not commands._TITLE_VERB.match(self._partial):
            self._stop_now(app)
            return
        if getattr(live, "error", None) is not None:
            self._warm_backup(app)               # while he still talks
        text = str(getattr(live, "partial", "") or "").strip()      # the live words are Scribe's
        if text and text != self._partial:
            self._partial = text
            if self._times is not None:
                self._times.live(text)
            if commands.stop_in_request(text, self.stop_word):
                self._stop_now(app)
                return
            if not self._no_box and not self._unsure:
                shown, said_wake = after_wake(text)    # only what follows "Hey Jarvis"
                shown = shown if said_wake else text
                if shown:
                    from . import passwords
                    self.overlay.partial(passwords.mask_live(shown))

        now = time.monotonic()
        quiet_s = self._quiet_for(x)
        elapsed = now - self._t0
        if self._speech_at is None:
            # A question gets 15 s to answer (design note: "give me some time").
            limit = float(self.stt.get("answer_timeout", 15.0)) if self._follow \
                else self.stt["no_speech_timeout"]
            if elapsed > limit:
                log.info("no answer to the question" if self._follow else "no command after wake word")
                self._close_live("no command")
                if self._follow:
                    app.cancel_follow_up()
                # Not on this (mic) thread: after a sure wake this pauses the video through
                # the media helper (4-10 s when it's stuck) and writes files (stress test
                # 2026-11-18; Mistakes: keep slow calls out of the mic loop).
                self._ended_later(app, said_nothing=True)
                self.state = "idle"
                if self._follow:
                    # "Not confirmed, so I didn't do it." stays up a moment (review
                    # 2026-11-18); hidden on this thread's clock (_step).
                    self._hide_at = time.monotonic() + NOTE_S
                else:
                    self.overlay.hide()
            return
        if self._follow:
            # An answer may start late in its 15-20 s window: count from its first word.
            elapsed = (len(self._audio) * BLOCK - self._speech_at) / RATE
        done = elapsed > self.stt["max_command"]
        if self._quiet_since is not None:
            # The VAD only reports silence after min_silence, so this is extra wait.
            extra = turn.extra(turn.fuller(self._partial, getattr(self._live, "partial", "")), DANGLING,
                               smart=self._way.uses("smart_end") and not self._follow)
            done = done or now - self._quiet_since >= extra
        if not done and quiet_s is not None and not self._follow and \
                self._way.uses("smart_end"):
            # A finished player command ("pause the video") needs no longer wait.
            done = quiet_s >= float(realtime.setting("closed_silence")) and turn.closed(
                after_wake(self._partial)[0],
                after_wake(getattr(self._live, "partial", "") or "")[0])
        if done:
            self.state = "busy"
            self._mark("end")
            live = self._end_live()              # the commit goes out first
            look = getattr(app, "prefetch_state", None)
            if look is not None and self._way.uses("commit"):
                look()                           # what is open, for Claude: its own thread
            early, self._early = self._early, None
            if early is not None:
                early.close()
            audio = np.concatenate(self._audio)[self._speech_at:]
            raw = (np.concatenate(self._raw_audio)[self._speech_at:]
                   if getattr(self, "_aec_used", False) else None)
            self._mark_flight(app, self._gen)        # "terminate" stops it from now on
            self._finisher = threading.Thread(
                # Scribe's live words are no second hearing of Scribe's own: none is passed.
                target=self._finish, args=(audio, "", app, "", raw, self._gen),
                kwargs={"marked": True, "live": live, "way": self._way, "early": early,
                        "held": bool(getattr(self, "_live_held", False)),
                        "times": self._times, "cid": self._cid},
                daemon=True, name="finish")
            self._finisher.start()

    _times, _times_gen = None, 0             # jarvis.timing
    _way = realtime.BEFORE
    _quiet = None            # the short voice detector (jarvis.turn), loaded when wanted
    _early = None            # this listen's early work (jarvis.early); None: none
    _committed_at = None     # samples of _audio when the final hearings started in a silence
    _recommits = 0           # how often he went on after that
    _missed = False          # he went on, and the short detector hasn't noticed yet
    _cid = None              # this command's voice log id, when a thrown away hearing needed it

    def _start_early(self) -> None:
        """A listen that takes the faster way: its short voice detector and early work."""
        self._early = None
        if self._way.parts & FAST_PARTS:
            try:
                if self._quiet is None:
                    self._quiet = turn.make_quiet(_path("models/silero_vad.onnx"), RATE)
                self._quiet.reset()
                self._early = early_work.begin(self, self._app)
                warm = getattr(getattr(self._app, "brain", None), "warm", None)
                if warm is not None and self._way.uses("prepare"):
                    warm()                       # its own thread; free
            except Exception:
                log.exception("the faster way didn't start; this command goes the usual one")
                self._way = realtime.BEFORE

    def _quiet_for(self, x: np.ndarray) -> float | None:
        """Seconds of silence by the short detector, or None (he talks, or the usual way).
        Early work starts and stops with it."""
        if self._quiet is None or not self._way.parts & FAST_PARTS:
            return None
        quiet_s = self._quiet.feed(x)
        if self._speech_at is None:
            return None
        quiet = self._commit_live(quiet_s)
        if self._early is not None:
            if not quiet:
                self._early.talking()
            else:
                self._early.quiet(lambda: np.concatenate(self._audio)[self._speech_at:],
                                  self._partial, self._live)
        return quiet_s

    def _mark(self, name: str, last: bool = False, at: float | None = None) -> None:
        if self._times is not None:
            self._times.mark(name, last, at)

    @staticmethod
    def _pick_hearing(whisper: str, parakeet: str, streaming: str) -> tuple[str, str]:
        """(main text, second hearing). Whisper first; Parakeet when Whisper is missing
        or said one of its stock phrases ("Thank you.") that it makes up on unclear
        sound; the other one is passed on as the second hearing."""
        from .whisper import looks_made_up
        if whisper and not looks_made_up(whisper):
            return whisper, parakeet or streaming
        if parakeet:
            return parakeet, (whisper if whisper and whisper != parakeet else streaming)
        # Never Whisper's made-up "Bye." / "Thank you." on its own (it once could turn
        # Jarvis off): the streaming hearing, or nothing.
        return streaming, ""

    def _finish(self, audio: np.ndarray, partial: str, app, alt: str = "",
                raw: np.ndarray | None = None, gen: int | None = None,
                marked: bool = False, live=None, held: bool = False,
                times=None, way=None, early=None, cid: str | None = None) -> None:
        # cid: the voice log id, if it has one already.
        # times: this command's timing marks (jarvis.timing), or None. way: how fast it may
        # go (jarvis.realtime.Way), or None. early: work begun before these final words.
        # gen: the generation this command belongs to. A second "Hey Jarvis" while this
        # runs (_second_wake) makes it old: the new listen then owns the box, the sound
        # and the listener's state, and nothing here may touch them.
        # marked: _listen_step already told the app the command is in flight.
        # live: the realtime cloud hearing, already committed (jarvis.scribe.LiveCall).
        gen = self._gen if gen is None else gen
        if not marked:
            self._mark_flight(app, gen)
        handed, said_nothing, relisten, again_after = False, True, False, False
        vlog, streaming, new_cid = self.voicelog, alt or partial, cid
        cid = None
        heard_w: dict = {}
        text_p = ""
        keep: dict = {}
        call, on_time, won = None, False, ""     # the cloud hearing (jarvis.scribe)
        hedge = False                            # the local hearing was enough: no wait
        skipped: list[str] = []                  # hearings not waited for (voice log)
        # This command's wake details, kept now: a second "Hey Jarvis" replaces them.
        wake_meta, wake_clip = dict(getattr(self, "_wake_meta", {})), self._wake_clip
        wake_check = self._wake_check
        spoken = audio                           # as the live session gets it (no gain)
        follow, pause_only = self._follow, self._pause_only
        wake_voice, wake_s = self._wake_voice, self._wake_s

        def current() -> bool:
            return gen == self._gen

        def hide() -> None:
            if current():
                self.overlay.hide()

        def hide_after_note() -> None:
            # An answer to Jarvis's question that came to nothing: the app's note ("Not
            # confirmed, so I didn't do it.") stays up a moment, then the listener
            # thread hides it (_step, if nothing new started).
            if not follow:
                hide()
            elif current():
                self._hide_at = time.monotonic() + NOTE_S

        def remember(**info) -> None:
            # What was heard and what became of it (jarvis.voicelog), once per command.
            if vlog is None or cid is None or keep:
                return
            keep.update(info)
            try:
                vlog.save(cid, audio, {
                    # None + "skipped": not waited for (its text never reached the brain)
                    "whisper": heard_w.get("text", ""),
                    "whisper_hi": None if "whisper_hi" in skipped else heard_w.get("hi", ""),
                    "parakeet": None if "parakeet" in skipped else text_p,
                    "skipped": skipped or None, "streaming": streaming, "follow_up": follow,
                    # Scribe's text even when late (None: not asked), and both times.
                    "scribe": None if call is None else call.text,
                    # realtime: from the end of speech, or from the commit scribe_lead_ms
                    # before it; batch: from the request
                    "scribe_ms": None if call is None or call.ms is None else round(call.ms),
                    "scribe_lead_ms": getattr(call, "lead_ms", None),
                    "scribe_late": None if call is None or hedge else not on_time,
                    "scribe_error": None if call is None or call.error is None
                    else str(call.error),
                    "scribe_mode": None if call is None
                    else ("realtime" if getattr(call, "live", False) else "batch"),
                    "hedge": hedge,
                    "whisper_ms": round(heard_w["ms"]) if "ms" in heard_w else None,
                    "hearing": won,
                    "wake": {k: wake_meta.get(k) for k in
                             ("stock", "personal", "voice", "echo", "strong", "unsure",
                              "again", "wake_heard")}
                    if wake_clip is not None else None, "gain": round(gain, 3),
                    **info},
                    # Its own scale: before echo cancelling the video makes it louder, so
                    # the cleaned audio's gain would clip it (review 2026-11-18).
                    raw=None if raw is None else
                    raw * min(gain, 0.9 / max(1e-6, float(np.max(np.abs(raw))))),
                    wake=wake_clip)
            except Exception:
                log.exception("voice log failed")
        try:
            from .scribe import QUIET_PEAK
            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            if peak < QUIET_PEAK:
                log.info("command too quiet (peak %.4f)", peak)
                if held and live is not None:
                    live.cancel("too quiet")         # held audio never goes out
                hide_after_note()                    # the note comes from cancel_follow_up
                return
            gain = min(20.0, 0.9 / peak)
            audio = audio * gain                     # quiet input hurts Parakeet
            if vlog is not None:
                cid = new_cid or vlog.new_id()

            t = time.monotonic()
            # ElevenLabs Scribe in the cloud (jarvis.scribe; design note: "make
            # the switch to ElevenLabs Scribe V3") starts first, next to Whisper's passes.
            # Realtime: the session the listener streamed to and committed at the end of
            # speech (its answer is on the way). Batch: one request now.
            # No audio leaves the PC in a dry run, or while another app records from the
            # mic (he's talking to that app; the listen is dropped for it too).
            sc, terms = getattr(app, "scribe", None), []
            if sc is not None and not getattr(app, "dry_run", False):
                pcs = getattr(self, "pc_sound", None)
                taken = pcs.mic_taken() if hasattr(pcs, "mic_taken") else None
                if taken:
                    log.info("cloud hearing skipped: %s is recording from the mic", taken)
                elif live is not None:
                    if not live.skipped:          # skipped: paused / resting, never opened
                        call, terms = live, list(live.terms)
                        live.command = cid        # its spend ledger line
                        if held and wake_check is not None:
                            self._send_when_sure(live, wake_check, spoken)
                elif not getattr(sc, "live", False) and sc.available():
                    terms = sc.keyterms(getattr(app, "memory", None))
                    call = sc.begin(audio.astype(np.float32), terms, command=cid)
            if live is not None and call is not live:
                live.cancel("not used")
            # Whose voice it is (~32 ms) is worked out while the hearings run ("commit").
            voiced: dict = {}

            def run_voice() -> None:
                try:
                    with self._voice_lock:           # the listener may score a wake
                        voiced["score"] = self.voice.score_cmd(audio)
                except Exception as e:
                    voiced["error"] = e
            scoring = None
            if way is not None and way.uses("commit"):
                scoring = threading.Thread(target=run_voice, daemon=True, name="voice-score")
                scoring.start()
            # Whisper on the GPU runs while Parakeet decodes on the CPU. One server for
            # both passes since 2026-11-18 02:00 (owner: free graphics memory). It serves
            # one request at a time and keeps decoding after a client gives up, so the
            # Hindi pass goes only after English is back, and only when it's needed:
            # Scribe can't be the main hearing and local Whisper is (Hindi titles need
            # it). Two servers ("two"): Hindi side by side from the start, as before.
            # Not ready (a game has the graphics card, starting, off): Parakeet alone.
            wh = getattr(app, "whisper", None)
            en_done, hi_done = threading.Event(), threading.Event()
            w_ready = wh is not None and getattr(wh, "ready", False)
            hindi_too = w_ready and bool(getattr(wh, "cfg", {}).get("hindi", True))
            shared = bool(getattr(wh, "shared", False))
            # The Hindi server loaded only when needed (owner 02:46): want_hindi() below.
            on_demand = bool(getattr(wh, "hindi_on_demand", False))

            def run_english() -> None:
                t_w = time.monotonic()
                try:
                    # Already heard while he was going quiet (jarvis.early): the same
                    # audio, so the same words; else now.
                    got = early.english(float(getattr(wh, "cfg", {}).get("timeout", 3.0))) \
                        if early is not None else None
                    if got is not None:
                        heard_w.update(got)
                    else:
                        hear_english(wh, audio.astype(np.float32), app, heard_w)
                except Exception as e:
                    heard_w["error"] = e
                finally:
                    heard_w["ms"] = (time.monotonic() - t_w) * 1000
                    if times is not None and "text" in heard_w:
                        times.mark("local")
                    en_done.set()

            def run_hindi() -> None:
                # Hindi / Punjabi titles survive as sounds (design note: "Seedhe
                # Maut" was lost). Into this command's own heard_w only: a late answer
                # can't reach another command.
                try:
                    if gen != self._gen:
                        heard_w["hi_error"] = "a second Hey Jarvis started over"
                        return                       # not worth the GPU any more
                    heard_w["hi"] = wh.transcribe(audio.astype(np.float32), language="hi")
                except Exception as e:
                    heard_w["hi_error"] = e
                finally:
                    hi_done.set()

            if w_ready:
                threading.Thread(target=run_english, daemon=True, name="whisper").start()
                if hindi_too and not shared and not on_demand:   # always-on Hindi server
                    threading.Thread(target=run_hindi, daemon=True, name="whisper-hi").start()
            else:
                en_done.set()
            if not hindi_too:
                hi_done.set()
            until = time.monotonic() + float(getattr(wh, "cfg", {}).get("timeout", 3.0)) + 0.5
            en_done.wait(max(0.0, until - time.monotonic()))
            from .scribe import choose, describe, local_is_enough
            from .whisper import looks_made_up
            english = heard_w.get("text", "")
            english_in = bool(english.strip()) and not looks_made_up(english)

            # Whisper's English and Scribe's live words agreeing on fixed command words ("pause the video") is
            # enough (lead, 2026-11-18): no wait. Else Scribe gets up to cloud_live_wait (realtime) / cloud_wait
            # (batch) more seconds.

            def backup() -> str:
                """Parakeet's words. It waits for its load: the sound is here, so nothing is lost."""
                if not getattr(self.final, "loaded", True):
                    log.info("hearing: loading the backup")
                    if not pause_only and (call is None or call.error is not None or failed):
                        self.overlay.message("No cloud hearing. Loading the backup, one moment.", status="Jarvis")
                try:
                    with self._final_lock:
                        return self._hear_final(audio.astype(np.float32))
                except Exception as e:
                    log.warning("parakeet failed (%s)", e)
                    return ""
            # Control mode's early work may settle on two local hearings (early.enough): it gets both, as before.
            pair = getattr(early, "hearing", None) is not None
            failed = False
            text_p = backup() if pair else ""
            hedge = pair and early.enough(english, text_p)
            if call is not None:
                local_ms = (time.monotonic() - t) * 1000
                hedge = hedge or local_is_enough(english, str(getattr(call, "partial", "") or ""))
                if not hedge:
                    on_time = call.wait(sc.wait_s)
                    if not getattr(call, "cancelled", False):   # not his "terminate"
                        sc.outcome(on_time and call.error is None, call.error)
                    failed = not on_time or call.error is not None
                if live is not None:
                    live.close()                  # has its answer, or is no longer waited for
                    with self._live_lock:
                        if self._live_flight is live:
                            self._live_flight = None
            # The backup only when neither the cloud nor Whisper has the words: no internet, no credit, an error,
            # or no cloud hearing asked.
            if not pair and (call is None or failed) and not english_in and current():
                text_p = backup()
            elif not pair:
                skipped.append("parakeet")
            local = self._pick_hearing(english, text_p, streaming)
            # The Hindi pass only when Scribe can't be the main hearing (none, late,
            # failed, nothing usable) and the hedge didn't decide.
            from .whisper import looks_made_up
            cloud = call.text if call is not None and on_time and call.error is None else ""
            if hindi_too and not hi_done.is_set() and not hedge \
                    and (not cloud.strip() or looks_made_up(cloud)):
                if not shared and not on_demand:
                    hi_done.wait(max(0.0, until - time.monotonic()))
                elif en_done.is_set() and current():
                    if on_demand and not getattr(wh, "hindi_ready", False):
                        # Load it now; wait no longer than the Hindi pass's own limit.
                        why = "ElevenLabs didn't answer in time" if call is not None                             else "there is no ElevenLabs hearing"
                        limit = float(getattr(wh, "cfg", {}).get("hindi_timeout", 1.5))
                        wh.want_hindi(why).wait(limit)
                    if not on_demand or getattr(wh, "hindi_ready", False):
                        run_hindi()                  # only after English is back
                    else:
                        log.info("the Hindi server isn't up yet: going on without the "
                                 "Hindi line")
            hindi_heard = heard_w.get("hi", "") if hi_done.is_set() else ""
            if hindi_too and not hi_done.is_set():
                skipped.append("whisper_hi")         # not sent, or not waited for
            pick = choose(cloud, local,
                          {"whisper": heard_w.get("text", ""), "parakeet": text_p,
                           "streaming": streaming, "hindi": hindi_heard},
                          sc.names_only(terms) if call is not None else ())
            text, alt, won = pick.text, pick.alt, pick.won
            if vocab.enabled():
                named = vocab.settle(text, (cloud, heard_w.get("text", ""), text_p, streaming),
                                     quicklane._NAMES())
                if named != text:
                    log.info("hearing: another name fits what the hearings have, and is on this PC")
                    # The second hearing stays another one than the first: what they differ in still counts.
                    text, alt = named, text if vocab.soundalike.same_spelling(named, alt) else alt
            if call is not None:
                log.info("hearing: %s", describe(call, on_time, pick, heard_w.get("ms"),
                                                 local_ms, sc, hedge=hedge))
            if "error" in heard_w:
                log.warning("whisper failed (%s); hearing: %s", heard_w["error"], won)
            if "hi_error" in heard_w:
                log.info("the Hindi pass didn't finish (%s)", heard_w["hi_error"])
            elif not hi_done.is_set():
                log.debug("the Hindi pass is still running; not waited for (%s)",
                          "local hearing enough" if hedge else "scribe answered")
            text = text or partial
            # Never a "Hey Jarvis" inside the command: only what followed the last one.
            text, alt, hindi, only_wake = self._after_last_wake(text, alt, pick.hindi)
            if not follow and only_name(text, alt):
                # Just "Jarvis," (24 Dec 2026 23:56: it went to Claude and waited 9 s).
                # Not after a wake its check says no to: that is dropped below.
                self._settle_wake(wake_meta, wake_check)
                if wake_drop_reason(wake_meta) is None:
                    text, only_wake = "", True
            from . import passwords
            text, m = passwords.guard(text, {"alt": alt, "hindi": hindi})
            if text == passwords.SPOKEN_WORDS:
                # A password said aloud: not in the log, and its sound isn't kept.
                alt, hindi, vlog, cid = m.get("alt") or "", "", None, None
            said_nothing = not text
            asr_ms = (time.monotonic() - t) * 1000
            if not current():
                remember(heard=text, dropped="a second Hey Jarvis started over")
                log.info("dropped %r: a second \"Hey Jarvis\" started over", text)
                return
            if only_wake:
                # Nothing after it yet: as if he had only just said "Hey Jarvis". The
                # listener thread listens again (a turned-down video stays down).
                remember(heard=text, dropped="ended with Hey Jarvis: listening again")
                relisten = True
                return

            if scoring is None:
                run_voice()
            else:
                scoring.join()
            if "error" in voiced:
                raise voiced["error"]                # as before: the command is dropped
            cmd_voice = voiced["score"]
            ok, fused = self.voice.accept(wake_voice, wake_s, cmd_voice, len(audio) / RATE)
            log.info("final %r (%.0f ms; second hearing %r; Hindi hearing %r); voice wake "
                     "%.2f cmd %.2f fused %.2f -> %s", text, asr_ms, alt, hindi,
                     wake_voice, cmd_voice, fused, "accept" if ok else "reject")
            if pause_only and text and ok and not commands.allowed_while_playing(text):
                remember(heard=text, dropped="not pause / shut down while sound played")
                log.info("ignored while the PC plays sound: %r", text)
                hide()
                return
            if not text or not ok:
                remember(heard=text, dropped="nothing heard" if not text else "voice check")
                if follow and current():
                    app.cancel_follow_up()
                if text and not pause_only and self.voice.probably_owner(wake_voice) \
                        and current():
                    # Likely the owner: say so instead of silently doing nothing.
                    self.overlay.message("I wasn't sure that was your voice, so I didn't do "
                                         "it. Say it again?", status="Jarvis")
                    time.sleep(2.5)
                hide_after_note()
                return
            from .hinglish import has_hindi
            self._settle_wake(wake_meta, wake_check)
            if not current():
                remember(heard=text, dropped="a second Hey Jarvis started over")
                return
            why = wake_drop_reason(wake_meta)
            if why and not follow:
                # The words ended before the check did, and it heard no "Hey Jarvis"
                # (design note, false wakes from talk and songs): nothing runs.
                # A wake over loud sound needs a yes: no answer counts as no.
                remember(heard=text, dropped="the wake clip has no Hey Jarvis")
                log.info("dropped %r: the wake clip has no \"Hey Jarvis\" (%s)", text, why)
                if self.learner is not None:
                    self.learner.outcome("neg?")
                self._ended(app, said_nothing=False)
                hide()
                return
            meta = dict(wake_meta, alt=alt, follow_up=follow,
                        hindi=hindi if has_hindi(hindi) else "", gen=gen)
            if cid is not None:
                meta["audio"] = cid
            if way is not None and way.parts:
                meta["way"] = way
            if early is not None:
                meta["early"] = early
            if times is not None:
                times.mark("heard")
                times.hearing(text, spoken, RATE, call if getattr(call, "live", False)
                              else None, cid)
                meta["times"] = times
            remember(heard=text, dropped=None)
            handed = True
            again_after = app.handle(text, meta)
        except Exception:
            log.exception("failed to finish command")
            hide()
        finally:
            if live is not None:                 # too quiet, failed: the socket closes too
                live.close()
                with self._live_lock:
                    if self._live_flight is live:
                        self._live_flight = None
            if early is not None:
                early.drop()                 # nothing of it outlives its command
            if not handed:
                self._land_flight(app, gen)     # nothing reached the app: nothing to stop
            # Under the lock, so a second "Hey Jarvis" comes either before this (then the
            # new listen owns the box, sound and state: nothing to do here) or after it.
            with self._state_lock:
                if not current():
                    log.info("a second \"Hey Jarvis\" took over; leaving the new listen be")
                elif relisten:
                    self._relisten_gen = gen     # carried out on the listener thread
                else:
                    if not handed:
                        if follow:
                            # Too quiet / failed: the question is over (it used to stay
                            # pending).
                            cancel = getattr(app, "cancel_follow_up", None)
                            if cancel is not None:
                                cancel()
                        self._ended(app, said_nothing)
                    self._after_due = again_after is True
                    self._hand_back(app, gen)

    @staticmethod
    def _after_last_wake(text: str, alt: str, hindi: str) -> tuple[str, str, str, bool]:
        """Keep only what followed the last "Hey Jarvis" in each hearing (owner,
        2026-11-18: it "shouldn't catch another hey Jarvis within it ever"). The fourth
        value: the main hearing had nothing after it, i.e. no command yet."""
        t_rest, t_found = after_wake(text)
        a_rest, a_found = after_wake(alt)
        h_rest, h_found = after_wake(hindi)
        if t_found and not t_rest and a_found and a_rest:
            t_rest, a_rest = a_rest, ""          # the second hearing caught the words
        if t_found or a_found or h_found:
            log.info("kept only what followed \"Hey Jarvis\"")    # no words: maybe a password
        return (t_rest if t_found else text, a_rest if a_found else alt,
                h_rest if h_found else hindi, t_found and not t_rest)
