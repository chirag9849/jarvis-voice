"""Ties it together: heard text -> command -> box on screen -> action.

    pythonw -m jarvis            # normal start (no console window)
    python -m jarvis --type      # type commands instead of speaking, for testing
    python -m jarvis --type --dry-run   # same, but nothing actually opens
"""
from __future__ import annotations

import argparse
import ctypes
import json
import re
import logging
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import commands, pace, realtime, refused, timing, titlemask, turn, whichbrowser
from .config import DATA_DIR, ROOT, load_config
from .memory import Memory
from .overlay import Overlay
from .tools import Confirm, Failed, Plan, Question, ToolError, Tools, moves_what_opened

_LAUNCHED = time.monotonic()     # the start's stages in the log count from here (main sets it)

log = logging.getLogger("jarvis")


def _health() -> str:
    """This process's memory and threads and what Windows can still hand out, for the log."""
    import psutil
    p = psutil.Process()
    m = p.memory_info()
    mb = 1024 * 1024
    out = (f"health: memory {m.rss // mb} MB, private {getattr(m, 'private', m.vms) // mb} MB, "
           f"threads {p.num_threads()}")
    if os.name == "nt":
        # MEMORYSTATUSEX: dwLength, dwMemoryLoad, then 7 sizes; the 4th is the free commit.
        buf = (ctypes.c_uint64 * 8)()
        buf[0] = ctypes.sizeof(buf)
        if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(buf)):
            out += f", free commit {buf[4] // mb} MB"
    return out


def _setup_logging() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    handler = RotatingFileHandler(DATA_DIR / "jarvis.log", maxBytes=1_000_000, backupCount=9,
                                  encoding="utf-8")
    handler.setFormatter(titlemask.Lines("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    # pythonw has no console: without this, a crash in a background thread vanishes
    # and leaves a running process with no box (the 2026-11-17 mic test hang).
    threading.excepthook = lambda a: log.error(
        "crash in thread %s", a.thread.name if a.thread else "?",
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    # The same for the main thread (2026-12-02): a start that failed there (a typo in
    # config.toml, a damaged data file) left jarvis.log with only the "launch" line.
    before = sys.excepthook
    if getattr(before, "jarvis_log", False):
        return

    def main_crash(kind, value, tb) -> None:
        if not issubclass(kind, (KeyboardInterrupt, SystemExit)):
            log.error("crash at start", exc_info=(kind, value, tb))
        before(kind, value, tb)
    main_crash.jarvis_log = True
    sys.excepthook = main_crash


def _app_package() -> str | None:
    """Name of the Windows app package this process runs inside, if any. Inside a
    package (e.g. when started from the Claude app) writes to AppData are silently
    redirected, so paths can differ from a normal launch."""
    k32 = ctypes.windll.kernel32
    n = ctypes.c_uint32(0)
    if k32.GetCurrentPackageFullName(ctypes.byref(n), None) == 15700:  # no package
        return None
    buf = ctypes.create_unicode_buffer(max(1, n.value))
    k32.GetCurrentPackageFullName(ctypes.byref(n), buf)
    return buf.value or "unknown"


JARVIS_MUTEX = "Local\\JarvisVoiceAssistant"
SETUP_MUTEX = "Local\\JarvisVoiceSetup"


def _claim(name: str) -> bool:
    """Hold a named mutex for the life of the process. False if someone else holds it."""
    ctypes.windll.kernel32.CreateMutexW(None, False, name)
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def _is_running(name: str) -> bool:
    h = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, name)   # SYNCHRONIZE
    if h:
        ctypes.windll.kernel32.CloseHandle(h)
    return bool(h)


def _single_instance() -> bool:
    """False if another Jarvis is already running."""
    return _claim(JARVIS_MUTEX)


class _BoxGate:
    """The box as the app sees it once a second "Hey Jarvis" has started a command over
    (Jarvis.restart_for_wake). While the replaced command is still winding down, what it
    shows ("Stopped.", "Working on it", a result, hiding the box) goes nowhere: the box
    belongs to the new listen (the listener has the real box). Everything else passes."""
    SHOWS = {"listening", "partial", "thinking", "final", "working", "message", "prompt",
             "level", "identify", "hide"}

    def __init__(self, real, app):
        self._real, self._app = real, app

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if name in self.SHOWS and self._app._superseded():
            def quiet(*a, **k):
                done = threading.Event()
                done.set()                       # hide().wait(...) returns at once
                return done
            return quiet
        return attr


# Jarvis's own "it didn't work" lines that tools.py, control.py, browser.py and
# streaming_flow.py return as plain text, whole sentences only (2026-12-25: they looked like a
# success). {name}: a program Jarvis knows or the command named, never a window's title.
_OWN_FAILURES = (
    r"{name} didn't (?:play|pause|move|go full screen|minimi[sz]e|maximi[sz]e|restore|close|"
    r"go back to its normal size|come to the front)(?:, even after I clicked)?\.",
    r"{name} didn't move: it (?:is still minimised|isn't answering|is still on screen \d+)\.",
    r"{name} hasn't opened a window yet, so I didn't move anything\.",
    r"{name} runs as administrator, so Windows doesn't let me move it\. Win \+ Shift \+ arrow does\.",
    r"{name} isn't playing any sound, so it has no volume to set\.",
    r"(?:{name} didn't start(?:, (?:and I couldn't bring (?:it|Netflix) up|even after I clicked))?|"
    r"I couldn't bring {name} up)\. Press play there\.",
    r"{name} (?:didn't open|isn't open(?: in {name})?)\.",
    r"I couldn't find (?:{name}|that window)\.", r"No YouTube video is open in {name}\.",
    r"Couldn't bring the app to the front\.", r"The tab changed, so I stopped\.",
    r"The app isn't in front any more, so I stopped\.",
    r"No video player is open\.", r"That window isn't responding\.",
    r"Netflix isn't open any more\.",
    r"I couldn't tell which window to move\.",
    r"I couldn't move it: the game that is running is in front\.",
    r"I couldn't read the volume, so I left it as it is\.",
    r"That app can't skip from here\.", r"It skipped \d+ of \d+, then stopped\.",
    r"Screen \d+(?: \(the [^().\n]{{1,40}}\))? isn't on\. Windows only sees \d+(?: and \d+)*\.",
    r"You have \d+ screens: say 1 to \d+\.",
    r"Windows didn't switch the sound to [^.!?\n]{{1,60}}\.")
# Actions that press and move things. Not the ones that read (answers, summaries, notes, chats,
# the screen agent): their text can be a page's or a person's words.
_OWN_FAILURE_TOOLS = frozenset({
    "media", "app_control", "window", "window_ctl", "volume", "audio_output", "open_app",
    "netflix_open", "next_episode", "streaming", "video", "youtube_play", "pick_video",
    "spotify_play", "spotify_resume", "pick_song", "playlist_song"})


def own_failure(tool: str, args: dict | None, said) -> bool:
    """Is this result one of Jarvis's own failure lines? For the box's colour only: the log
    stays "done: ...", because learning, the wake word's samples and "undo" read it."""
    if tool not in _OWN_FAILURE_TOOLS or not isinstance(said, str) or not said:
        return False
    from . import control, wincontrol
    names = {"It", "App", "The video player", whichbrowser.name(), *control.APP_NAMES.values(),
             *control.FRIENDLY.values(), *wincontrol.NAMES.values()}
    names |= {str((args or {}).get(k) or "") for k in ("app", "name")} - {""}
    name = "(?i:" + "|".join(re.escape(n) for n in names) + ")"
    return any(re.fullmatch(p.format(name=name), said) for p in _OWN_FAILURES)


class Jarvis:
    def _in_call(self) -> bool:
        """A call app (not dictation) has the mic right now."""
        pcs = getattr(getattr(self, "listener", None), "pc_sound", None)
        return bool(pcs is not None and hasattr(pcs, "call_app") and pcs.call_app())

    def __init__(self, cfg: dict, dry_run: bool = False):
        self.cfg = cfg
        self.dry_run = dry_run
        self.memory = Memory()
        self.tools = Tools(cfg, self.memory)
        self.overlay = Overlay(cfg["overlay"])
        # A call on (Meet, Zoom): the box shows in his screen share (design note).
        self.overlay.in_call = self._in_call
        self.brain = None        # local model, plugged in once chosen
        self.listener = None     # wake word + voice ID + speech-to-text
        self.whisper = None      # GPU speech-to-text for commands (jarvis.whisper)
        self._busy = threading.Lock()
        self._stopping = False
        self.credit_check = not dry_run  # low Claude credit note (off in tests and dry runs)
        # Ask-back: set when Jarvis asked a question and is waiting for the answer.
        self._pending: dict | None = None
        self.extras_on = False          # the feature modules (jarvis.extras), set by _startup
        self._held_box = False          # a box held until his key press (a timer ended): its owner
        self.follow_up: str | None = None    # question to keep on screen while listening
        self._cancel = threading.Event()     # set by the stop word ("terminate")
        self._ctx: dict | None = None        # open-tabs context being read in the background
        self._wake_paused_at = 0.0           # when "Hey Jarvis" last paused a video (a design rule)
        self._wake_paused: list | None = None   # exactly what it paused (None: media key)
        # "Which monitor is which": each screen shows its number (the owner's numbers).
        self.tools.show_screens = self._show_screens
        self.tools.set_theme = lambda name: self.overlay.set_theme(name)
        self.tools.cancel = self._cancel        # "terminate" also stops a dictation
        try:
            from . import control
            control.SCREEN_ORDER = list(cfg.get("screens", {}).get("by_refresh",
                                                                   control.SCREEN_ORDER))
        except Exception:
            log.debug("couldn't set the screen order", exc_info=True)
        self.ducker = None                   # turns playing apps down while listening
        self._duck: dict | None = None       # set while they're down: {"strong": bool}
        # The last command that ran ({tool, args, heard, at}), so "no, I meant X" / "undo
        # that" right after it can be read as a correction (brain.corrects_last).
        self._last_cmd: dict | None = None
        # Learning from confirmed commands (design note, "do 2,4"): the store
        # and memorized commands (jarvis.learnlocal), the idle replay through the backup
        # brain (jarvis.idlereplay). Set up by _startup only (real starts).
        self.lane = None
        self.replayer = None
        self._learn_last = 0.0               # time.time() of the last command logged
        self._learn_dirty = False            # a command came since the last refresh
        self._media_checks = False           # log "check: ok/no" after a play / pause

    def _show_screens(self) -> None:
        from .control import monitors
        if hasattr(self.overlay, "identify"):
            self.overlay.identify(monitors())

    def cancel_follow_up(self) -> None:
        pending = self._pending
        self._pending = None
        self.follow_up = None
        self._answer_window(None)            # "allowed, allowed" no longer awaited
        if pending and pending.get("confirm"):
            # No answer to "... Say 'allowed, allowed'": nothing is done, and the box
            # says so (design note).
            log.info("no confirmation came for %r: nothing done",
                     titlemask.line(pending["confirm"].question))
            try:
                self._log_command({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                   "heard": "(no answer)", "answering": pending["question"],
                                   "confirmed": False, "outcome": "not confirmed (silence)"})
                self.overlay.message("Not confirmed, so I didn't do it.", status="Jarvis")
                # Nothing else hides it (review 2026-11-18: a too-quiet answer left it up
                # for good): gone after a moment, unless a new listen took the box.
                timer = threading.Timer(self.NOTE_S, self._hide_if_idle)
                timer.daemon = True
                timer.start()
            except Exception:
                log.debug("couldn't show the cancelled confirmation", exc_info=True)
        self.end_duck(pause=False)           # no answer came: the video comes back up

    NOTE_S = 1.6            # a short note (e.g. "Not confirmed") stays this long

    def _hide_if_idle(self) -> None:
        """Hide the box if nothing new is using it (the listener idle, no command)."""
        busy = getattr(self, "_busy", None)
        if getattr(getattr(self, "listener", None), "state", "idle") == "idle" and \
                not (busy is not None and busy.locked()):
            self.overlay.hide()

    # ---- a second "Hey Jarvis" starts the command over (design note) ------------

    # Learning (set by _startup; these class defaults keep tests that build the app with
    # __new__ on the old path: no store, no memorized answers, no media check).
    lane = None
    replayer = None
    _learn_last = 0.0
    _learn_dirty = False
    _media_checks = False

    control = None       # jarvis.control_live.ControlLive while control mode is on

    _gen = 0             # the listener's generation: bumped by each second "Hey Jarvis"
    _cmd_gen = None      # the generation of the command in `handle` right now

    def restart_for_wake(self, gen: int | None = None) -> bool:
        """A second "Hey Jarvis" while a command was being said or carried out ("say I
        say hey Jarvis open YouTube, but then I instantly say hey Jarvis open Netflix,
        then it should cancel the open YouTube and open Netflix instead"). The command in
        progress stops like "terminate" (what already ran can't be undone; nothing more
        of it runs), a question Jarvis asked is dropped, and its box and sound calls go
        nowhere from now on (_BoxGate, _handle). A turned-down video stays down for the
        new command. Returns whether the sound is turned down."""
        self._gen = max(self._gen + 1 if gen is None else gen, self._gen)
        if not isinstance(self.overlay, _BoxGate):
            self.overlay = _BoxGate(self.overlay, self)
        if self._busy.locked():
            self._cancel.set()
            timing.mark("stop")
        self._cut_event().set()      # the old command's message on screen goes now (_flash)
        pending, self._pending = self._pending, None
        self.follow_up = None
        if pending and pending.get("confirm"):
            # A "... Say 'allowed, allowed'" left unanswered: nothing is done, and the log
            # says so (review 2026-11-18: it vanished without a trace).
            self._answer_window(None)
            log.info("a second \"Hey Jarvis\": %r not confirmed, nothing done",
                     titlemask.line(pending["confirm"].question))
            self._log_command({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "heard": "(a second Hey Jarvis)",
                               "answering": pending["question"], "confirmed": False,
                               "outcome": "not confirmed (a second Hey Jarvis)"})
        return self._duck is not None

    def _superseded(self) -> bool:
        """The command in progress was replaced by a second "Hey Jarvis" (in control mode:
        it was stopped or changed; its gen is then the run itself)."""
        return self._replaced(self._cmd_gen)

    def _replaced(self, gen) -> bool:
        """gen: a command's generation, or its run in control mode; None: not known."""
        dropped = getattr(gen, "dropped", None)
        if dropped is not None:
            return bool(dropped)
        return gen is not None and gen < self._gen

    # ---- "terminate" from the end of speech on (stress test 2026-11-18) ----------------
    # Whisper / Parakeet take 0.2-6.5 s after he stops talking, before handle() runs. A
    # "terminate" then was lost: the trained ear only acted while _busy was held, and the
    # speech ear's _cancel was cleared when handle() started. Now the listener marks the
    # command "in flight" when it hands it to the finish thread; a stop meanwhile is kept
    # with it, and handle() stops it before deciding anything.

    _flight: dict | None = None  # {"gen", "stop"}: speech ended, not in handle() yet
    _handle_done = False         # handle() is past its last box (only its _busy is left)
    _stop_box = False            # "Stopping · Terminate" is up; handle() hides it at the end
    _stop_lock = threading.Lock()

    def command_in_flight(self, gen: int | None = None) -> None:
        """The listener: the owner stopped talking, the command goes to speech-to-text."""
        with self._stop_lock:
            self._flight = {"gen": gen, "stop": False}

    def command_dropped(self, gen: int | None = None) -> None:
        """The listener: that command won't reach handle() (too quiet, voice check, a
        second "Hey Jarvis"...). Only its own flight: a newer one stays."""
        if self._take_flight(gen):
            with self._stop_lock:
                if not self._busy.locked():
                    self._stop_box = False   # the listener hides or replaces that box

    def _take_flight(self, gen: int | None) -> bool:
        """End this command's flight. True if "terminate" came during it."""
        with self._stop_lock:
            f = self._flight
            if f is None or (gen is not None and f["gen"] is not None and f["gen"] != gen):
                return False
            self._flight = None
            return bool(f["stop"])

    def _cut_event(self) -> threading.Event:
        """Set by a second "Hey Jarvis" or "terminate": the message on screen ends now."""
        ev = self.__dict__.get("_cut")
        if ev is None:
            ev = self.__dict__.setdefault("_cut", threading.Event())
        return ev

    # ---- "Hey Jarvis" while a video or song plays -------------------------------------

    # Actions that start something playing: what was turned down is paused first, so two
    # things don't play at once (before: the wake word had already paused it).
    STARTS_MEDIA = {"spotify_play", "spotify_resume", "youtube_play", "video", "pick_video",
                    "pick_song", "playlist_song", "netflix_open", "next_episode",
                    "open_place", "media",
                    "streaming", "appletv"}          # 2026-11-21: Prime / Hotstar, Apple TV
    # Their ops that start something; the rest (search, open a page, pause, full screen)
    # don't, so what was turned down just comes back up.
    _PLAYING_OPS = {"streaming": {"play", "resume"},
                    "appletv": {"play", "play_pause", "play_title"}}
    # Fixed phrases that change nothing he'd miss: ignored after an unsure wake.
    QUIET_IF_UNSURE = {"spend", "api_resume", "credit", "local_progress", "guardian",
                       "agents", "stocks"}

    def duck_for_wake(self, strong: bool = False) -> None:
        """Turn what's playing down while the owner speaks (jarvis.duck). strong: sure it
        was him; then saying nothing after "Hey Jarvis" pauses (a design rule)."""
        if self._duck is not None:
            self._duck["strong"] = self._duck["strong"] or strong
            return
        self._duck = {"strong": strong}
        if not self.dry_run and self.ducker is not None:
            self.ducker.duck()

    def end_duck(self, pause: bool = False, wait: bool = False) -> None:
        """Bring the sound back up; pause it first if asked (exactly what plays)."""
        duck, self._duck = self._duck, None
        if duck is None:
            return
        if pause and not self.dry_run:
            paused = self._pause_what_plays()
            if paused:
                self._wake_paused, self._wake_paused_at = paused, time.monotonic()
            self.memory.note("Hey Jarvis (while playing)", "paused")
            self._log_command({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "heard": "(Hey Jarvis while a video or song was playing)",
                               "tool": "media", "source": "wake",
                               "args": {"action": "pause",
                                        "apps": [s.label() for s in paused or []]},
                               "outcome": "paused" if paused else "nothing to pause"})
        if self.ducker is not None and not self.dry_run:
            # After a pause, wait a moment so the sound doesn't come back before it stops.
            self.ducker.restore(delay=0.3 if pause else 0.0)
            if wait:
                self.ducker.wait(1.5)

    def wake_ended(self, said_nothing: bool) -> None:
        """The listener got no command after a wake (silence, or words it rejected).
        Nothing said after a sure "Hey Jarvis" = pause (a design rule); else sound back up."""
        if self._duck is not None:
            self.end_duck(pause=said_nothing and bool(self._duck.get("strong")))

    # ---- the pipeline after speech-to-text ------------------------------

    def handle(self, text: str, meta: dict | None = None) -> None:
        """meta (from the listener): the wake word's scores, the PC sound check, and the
        second speech recogniser's hearing ("alt")."""
        from . import passwords
        text, meta = passwords.guard(text.replace("﻿", "").strip(), meta)
        if not text or self._stopping:
            self.command_dropped((meta or {}).get("gen"))   # nothing to run: not in flight
            return
        if not self._take_lane(text, meta or {}):
            self.command_dropped((meta or {}).get("gen"))
            return
        try:
            self._lane_no += 1
            self._handle_done = False
            try:
                self._handle(text, meta or {})
            except Exception:
                log.exception("failed on %r", text)
                self._flash(self.WENT_WRONG, error=True)
            finally:
                # A "terminate" that came as the box faded out (the action had run)
                # opened "Stopping" after the last hide, and nothing hid it (stress test
                # 2026-11-18). From here on _heard_stop shows nothing; this hides it
                # (before _cmd_gen goes: a replaced command's box stays gated).
                with self._stop_lock:
                    self._handle_done = True
                    stop_box, self._stop_box = self._stop_box, False
                if stop_box:
                    if self.follow_up and not self._superseded():
                        # It came as a question went up: the stop wins (a design rule).
                        log.info("stop word: dropping the question %r",
                                 titlemask.line(str(self.follow_up)))
                        self.cancel_follow_up()
                    self.overlay.hide()
                self._cmd_gen = None             # no command in progress (_superseded)
                from . import spend
                spend.end_command()              # later paid calls: no command
        finally:
            self._busy.release()

    # ---- a command that hangs (25 Dec 2026) --------------------------------------------
    # One command at a time holds _busy. One stuck in a call that ignores "terminate" (a
    # hung app asked through Windows) held it for good: every later command, "shut down"
    # too, waited behind it without a word.
    SHUT_WAIT_S = 5.0        # "shut down" lets the running command stop for this long
    HUNG_S = 30.0            # not over this long after its stop: hung (longest seen 17 s)
    EXIT_S = 20.0            # turning off past a hung command: the process ends by then
    STUCK_NOTE_S = 8.0
    _lane_no = 0             # which command holds _busy
    _stop_watch = None       # the timer of the last "terminate" (_watch_stop)

    def _take_lane(self, text: str, meta: dict) -> bool:
        """Wait for the command before this one, as ever. False when this one won't run:
        the one before hangs (said in the box), or this is "shut down" and it has run."""
        if self._busy.acquire(blocking=False):
            return True
        shut = False
        if not meta.get("unsure"):
            hit = commands.match(text, self.cfg["commands"].get("mode", "model"))
            shut = bool(hit) and hit[0] == "jarvis_shutdown"
        if shut:
            self._cancel.set()
        gen, began, stopped = meta.get("gen"), time.monotonic(), None
        while not self._busy.acquire(timeout=0.25):
            now = time.monotonic()
            if self._stopping:
                return False
            if shut and now - began >= self.SHUT_WAIT_S:
                if self._replaced(gen):              # the new listen has the box and sound
                    log.info("not shutting down: a second \"Hey Jarvis\" replaced it")
                elif self._take_flight(gen):         # "terminate", a click or a key
                    log.info("not shutting down: he took it back")
                    self._lane_note("Not turned off.", self.NOTE_S)
                else:
                    self._shut_down_past_it()
                return False
            if not self._cancel.is_set():
                stopped = None                       # it may take its time
            elif stopped is None:
                stopped = now
            elif now - stopped >= self.HUNG_S:
                log.warning("not running %r: the command before it hangs", text)
                if not self._replaced(gen):
                    self._say_stuck()
                return False
        return True

    def _shut_down_past_it(self) -> None:
        """"Shut down" (a design rule) while a command hangs: off all the same."""
        log.error("shutting down past a command that hangs%s", self._stacks())
        if isinstance(self.overlay, _BoxGate):
            self.overlay = self.overlay._real        # the gate belongs to the hung command
        t = threading.Timer(self.EXIT_S, lambda: os._exit(0))    # a part may hang with it
        t.daemon = True
        t.start()
        self.shutdown()

    def _say_stuck(self) -> None:
        """The last command was stopped and still isn't over: say so, and what works."""
        log.error("a command hangs%s", self._stacks())
        self._lane_note("I'm stuck on the last command, so I can't do anything new yet. Say "
                        "\"Hey Jarvis, shut down\" to turn me off.", self.STUCK_NOTE_S,
                        error=True)

    def _lane_note(self, text: str, seconds: float, error: bool = False) -> None:
        """A note past the hung command's box gate. No command goes on from here: what the
        wake turned down comes back up, and "Stopping" is over."""
        self.end_duck()
        with self._stop_lock:
            self._stop_box = False
        box = self.overlay._real if isinstance(self.overlay, _BoxGate) else self.overlay
        gen, cut = self._gen, self._cut_event()
        cut.clear()
        box.message(text, status="Jarvis", error=error)
        cut.wait(seconds)
        if self._gen == gen:                         # else a new listen has the box
            box.hide()

    @staticmethod
    def _stacks() -> str:
        """Where every thread is now, for the log."""
        names = {t.ident: t.name for t in threading.enumerate()}
        return "".join(f"\n--- {names.get(i, i)}\n" + "".join(traceback.format_stack(f))
                       for i, f in sys._current_frames().items())

    def _watch_stop(self) -> None:
        """After a "terminate": if that command still isn't over HUNG_S later, say so
        ("Stopping" stayed up for good)."""
        old, t = self._stop_watch, threading.Timer(self.HUNG_S, self._still_stuck, args=(self._lane_no,))
        self._stop_watch = t
        t.daemon = True
        t.start()
        if old is not None:                      # one at a time: each stop left a thread for 30 s
            old.cancel()

    def _still_stuck(self, lane_no: int) -> None:
        if self._stopping or self._lane_no != lane_no or not self._busy.locked() or \
                self._handle_done or not self._cancel.is_set() or self._superseded():
            return
        self._say_stuck()

    def pause_from_wake(self) -> None:
        """'Hey Jarvis' while a video or song plays: pause it straight away (rule 18;
        the words after the wake word get drowned out by the video)."""
        if not self._busy.acquire(blocking=False):
            return
        entry = {"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "heard": "(Hey Jarvis while a video or song was playing)",
                 "tool": "media", "args": {"action": "play_pause"}, "source": "wake"}
        try:
            if not self.dry_run:
                self._wake_paused = self._pause_what_plays()
                entry["args"] = {"action": "pause", "apps": [s.label() for s in
                                                             self._wake_paused or []]}
            entry["outcome"] = "paused"
            self._wake_paused_at = time.monotonic()
            self.memory.note("Hey Jarvis (while playing)", "paused")
            self.overlay.message("Paused.", status="Jarvis")
            time.sleep(1.2)
            self.overlay.hide().wait(1.0)
        finally:
            self._busy.release()
            self._log_command(entry)

    def _pause_what_plays(self) -> list | None:
        """Pause exactly the media apps that are playing (jarvis.media). Never the media
        key: on this PC Windows sends it to a headphone keep-alive, and when nothing was
        listed as playing it could START something (19:01:40, 2026-11-17). [] if
        nothing was playing or the media helper failed twice."""
        from .media import shared
        for attempt in (1, 2):
            try:
                paused = shared().pause_playing()
                if paused:
                    log.info("paused %s", ", ".join(s.label() for s in paused))
                else:
                    log.info("nothing listed as playing, so nothing paused")
                return paused
            except Exception:
                log.warning("media sessions failed (try %d)", attempt, exc_info=True)
        return []

    # ---- stop word and context ------------------------------------------

    def request_stop(self) -> None:
        """The owner said the stop word: cancel the command in progress, if any, also one
        still being turned into text (in flight)."""
        if self.control is not None:
            return self.control.stop_word()
        with self._stop_lock:
            if self._flight is not None:
                self._flight["stop"] = True
            again = self._cancel.is_set()
            self._cancel.set()
        if not again:
            self._watch_stop()
        timing.mark("stop")

    def prefetch_context(self) -> None:
        """Called when the listener starts listening: read which YouTube videos are open
        in Brave (~0.3 s) while the owner is still talking, so the model knows."""
        box = {"done": threading.Event(), "text": None}
        self._ctx = box
        if (self.cfg.get("speed") or {}).get("keepalive_s"):
            # Claude's connection opens while he still talks (free, ~0.35 s; 2026-12-25).
            warm = getattr(self.brain, "warm", None)
            if warm is not None:
                warm()

        def work() -> None:
            # What's playing and open right now, so the model can tell "play the music"
            # (carry on) from "play X" (find X). 2026-11-17: without this it searched
            # Spotify for "music" and for "Sportify".
            lines = []
            playing = ""
            try:
                from .media import shared
                playing = shared().summary()      # every app playing or paused
                lines.append(playing)
            except Exception:
                log.debug("couldn't read the media sessions", exc_info=True)
            if "Spotify" not in playing:
                try:
                    from .spotify import state
                    lines.append(state())
                except Exception:
                    log.debug("couldn't read Spotify's state", exc_info=True)
            try:
                from .control import in_front
                lines.append(in_front())
            except Exception:
                log.debug("couldn't read the window in front", exc_info=True)
            try:
                from .browser import open_videos_summary
                lines.append(open_videos_summary())
            except Exception:
                log.debug("couldn't read the open tabs", exc_info=True)
            try:
                from .control import screens_summary
                lines.append(screens_summary())        # "move Brave to screen 2"
            except Exception:
                log.debug("couldn't read the screens", exc_info=True)
            lines = [line for line in lines if line]
            box["text"] = ("Right now: " + " ".join(lines)) if lines else None
            box["done"].set()

        threading.Thread(target=work, daemon=True, name="context").start()

    _looked = None           # what is open, read ahead for the next question

    def prefetch_state(self) -> None:
        """Called at the end of his words: the tabs and windows Claude may need are read
        while the final hearing is on its way, not after it (2026-12-25). Never raises."""
        box, look = self._ctx, getattr(getattr(self, "brain", None), "look", None)
        if box is not None and look is not None:
            box["state"] = look()

    def _context_now(self) -> str | None:
        box = self._ctx
        if box is None:
            self.prefetch_context()
            box = self._ctx
        t0, times = time.monotonic(), timing.current()
        box["done"].wait(1.5)
        if times is not None:
            times.add("context_wait", (time.monotonic() - t0) * 1000)
        self._ctx = None
        self._looked = box.get("state")
        return box["text"]

    def _log_command(self, entry: dict) -> None:
        """One JSON line per command in data/command_log.jsonl: what was heard, what was
        decided and by whom, how long the model took, and how it ended. Used later to
        hard-code the owner's common requests (2026-11-17)."""
        try:
            path = Path(self.cfg["commands"].get("log", "data/command_log.jsonl"))
            path = path if path.is_absolute() else DATA_DIR.parent / path
            from .voicelog import rotate_if_big
            rotate_if_big(path)                  # over ~20 MB: kept as .1, a new one starts
            from .redact import scrub            # a password typed from Telegram: dots
            clean = titlemask.said(scrub(entry))  # a code, password or card number he said
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(clean, ensure_ascii=False) + "\n")
            from . import patterns               # "what he usually does next" (2026-11-24)
            if patterns.enabled():
                patterns.saw(entry)
        except Exception:
            log.exception("couldn't write the command log")
            clean = None
        try:
            # A failure then a retry that worked teaches a fix (jarvis.selflearn,
            # 2026-11-27); Telegram commands reach it through its log handler.
            from . import habits, selflearn
            if selflearn.enabled() and isinstance(clean, dict):
                selflearn.observe(clean)
            if isinstance(clean, dict):
                habits.saw(clean)        # a corrected habit stops now, not at the next build
        except Exception:
            log.debug("selflearn: observe failed", exc_info=True)

    def _stopped(self, text: str, entry: dict) -> None:
        log.info("stopped by the stop word: %r", text)
        from . import routines, whenends
        whenends.terminated()       # "Hey Jarvis, terminate" during its warning
        routines.terminated()       # ...or during a scheduled routine's 15 seconds
        routines.drop_question()    # its "save it?" / "delete it?" too
        entry["outcome"] = "stopped"
        from . import stage
        if not (entry.get("tool") == "steps" and stage.moved() and any(
                s.get("tool") in stage.ACTIONS for s in (entry.get("args") or {}).get("steps") or [])):
            self._undo_starts(entry.get("tool", ""), entry.get("args"))      # else "say undo" holds
        self._pending = None
        self.follow_up = None
        if not getattr(self._cmd_gen, "dropped", False):     # control mode: maybe only talk
            self.memory.note(text, "stopped")
        self._flash("Stopped.")

    # ---- the pipeline after speech-to-text --------------------------------

    def _handle(self, text: str, meta: dict | None = None) -> None:
        hold = self.cfg["overlay"]["hold_ms"] / 1000
        pending, self._pending = self._pending, None
        if pending and "at" in pending and \
                time.monotonic() - pending["at"] > self.ANSWER_WITHIN_S:
            # A question nobody answered must not turn a much later wake into its
            # "answer" (review 2026-11-17: it could stay pending for hours).
            log.info("dropping the old question %r", titlemask.line(pending.get("question") or ""))
            pending = None
        meta = meta or {}
        timing.run(meta.get("times"))
        realtime.run(meta.get("way"))
        entry = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "heard": text,
                 "answering": pending["question"] if pending else None}
        if meta.get("alt"):
            entry["heard_2"] = meta["alt"]
        if meta.get("hindi"):
            entry["heard_hi"] = meta["hindi"]
        if meta.get("audio"):
            entry["audio"] = meta["audio"]       # data/voice_log/<day>/<id>.wav
        # Paid calls from here on belong to this command (jarvis.spend): its voice log id
        # (the same id as its ElevenLabs line), else its command log time.
        from . import spend
        spend.set_command(entry.get("audio") or entry["t"])
        if "voice" in meta:
            entry["wake"] = {k: meta[k] for k in ("stock", "personal", "voice", "echo")
                             if k in meta}
        # "terminate" while it was being turned into text (in flight) stops it here. Else
        # an old stop (for a command that's over) is forgotten.
        stop_early = self._take_flight(meta.get("gen"))
        if not stop_early:
            self._cancel.clear()
        # A second "Hey Jarvis" (restart_for_wake) may have replaced it already, or will.
        self._cmd_gen = meta.get("gen", self._gen)
        try:
            if self._superseded():
                entry["outcome"] = "stopped"
                log.info("not running %r: a second \"Hey Jarvis\" replaced it", text)
            elif stop_early:
                log.info("\"terminate\" came while %r was being heard", text)
                self._ctx = None
                self._answer_window(None)
                if pending and pending.get("confirm"):
                    entry["confirmed"] = False
                self._stopped(text, entry)
            elif pending and pending.get("confirm"):
                self._ctx = None
                self._answer_confirm(text, pending, entry, meta)
            elif pending and pending.get("on_answer") and \
                    not commands.says_stop(text, self.cfg["general"].get("stop_word",
                                                                         "terminate")) and \
                    self._answer_module(text, pending, entry, meta):
                self._ctx = None                     # a feature module took its answer
            else:
                self._answer_window(None)            # a confirmation window is over
                if pending and pending.get("on_answer"):
                    pending = None                   # not its answer: a new command
                self._decide_and_act(text, hold, pending, entry, meta)
        finally:
            replaced = self._superseded()
            if replaced:
                # The new listen owns the turned-down sound and any question now.
                entry["replaced"] = "stopped or changed in control mode" \
                    if "control" in meta else "a second Hey Jarvis"
                self._pending = None
                self.follow_up = None
            elif self._duck is not None and self._pending is None and \
                    not (self.control is not None and self.control.hearing_him()):
                # Done (not waiting for an answer): the turned-down sound comes back.
                self.end_duck(pause=False)
            times = meta.get("times")
            timing.over(times)
            if meta.get("early") is not None:
                meta["early"].drop()             # what nobody confirmed is undone, counted
            # Only the log's word for it: a screen task that didn't get there is "failed".
            logged = self._honest(entry)
            if "control" in meta:
                entry["mode"] = logged["mode"] = "control"
            if not (entry.get("outcome") == "halted" or meta.get("no_wake") and (      # (a long job: one row, at its end)
                    "tool" not in entry or
                    str(entry.get("outcome", "ignored")).startswith("ignored"))):
                # Control mode, no "Hey Jarvis": talk that only sounded like a request, or
                # that was dropped before anything was decided, is not kept.
                self._log_command(logged)
                self._learn_after(entry)
            if "control" in meta:
                meta["control"].append(entry)
            self._work_out(times)
            timing.finish(times, logged)
            if not pending and "control" not in meta:
                self._learn(entry)
            if not replaced:
                self._credit_note(entry)
                self._phrase_note(entry)
                self._learn_note(entry)

    @staticmethod
    def _honest(entry: dict) -> dict:
        """The entry for the log. A screen task answers in plain words also when it failed,
        so its outcome read "done: I couldn't ..." and was counted and learnt from as a
        success (2026-12-21). What Jarvis does next is not changed by this: no second try,
        no more spend."""
        out = str(entry.get("outcome") or "")
        reps = [r for r in entry.get("agent") or [] if isinstance(r, dict)]
        if out.startswith("done") and any(not r.get("done") and not r.get("asks")
                                          for r in reps):
            return dict(entry, outcome="failed" + out[4:])
        return entry

    def _work_out(self, times) -> None:
        """For the timing record, after the command: when his last word ended, and from
        which live text on the local lanes would have chosen the same (nothing runs)."""
        if times is None:
            return
        mode = self.cfg["commands"].get("mode", "model")
        try:
            times.work_out(lambda t: timing.lane_choice(t, mode))
        except Exception:
            log.debug("timing: couldn't work out the hearing", exc_info=True)

    def _learn_note(self, entry: dict) -> None:
        """After a command that did something: the nightly review's line ("Learnt 3 fixes
        overnight ..."), once (jarvis.selflearn.take_note). Real starts only."""
        if not getattr(self, "_phrase_notes", False) or getattr(self, "dry_run", False) or \
                self._pending is not None or not str(entry.get("outcome", "")).startswith(
                    ("done", "answered", "failed")):
            return
        try:
            from . import selflearn
            text = selflearn.take_note() if selflearn.enabled() else None
        except Exception:
            log.debug("learn note failed", exc_info=True)
            return
        if text:
            log.info("selflearn: %s", text)
            self._flash(text, reading=True, status="Learnt overnight")

    def _phrase_note(self, entry: dict) -> None:
        """After a command that did something: phrase training's result line, once
        ("Batch 1: Whisper 37% -> 33% words wrong ..."), when a batch finished learning in
        the background while Jarvis ran. Real starts only (`_phrase_notes`)."""
        if not getattr(self, "_phrase_notes", False) or self._pending is not None or not str(
                entry.get("outcome", "")).startswith(("done", "answered", "failed")):
            return
        try:
            from .phrase_learn import take_summary
            text = take_summary()
        except Exception:
            log.debug("phrase summary failed", exc_info=True)
            return
        if text:
            log.info("phrase training: %s", text)
            self._flash(text, reading=True, status="Phrase training")

    def _input_should_arm(self) -> bool:
        """jarvis.inputwatch: is a command in progress (listening, deciding, running, or
        a question waiting)? Not while he dictates to another app (Wispr Flow): his keys
        and clicks belong there."""
        lis = getattr(self, "listener", None)
        if lis is None or self._stopping:
            return False
        if getattr(self, "_held_box", False) or self.is_away():
            return True              # a held box (timer) or away mode waits for him
        if self.control is not None:
            return self.control.can_pause()      # his click pauses the task, once
        running = self._busy.locked() and not self._handle_done
        if not (running or lis.state != "idle" or self.follow_up):
            return False
        pcs = getattr(lis, "pc_sound", None)
        return not (hasattr(pcs, "mic_taken") and pcs.mic_taken())

    def _input_stop(self, kind: str) -> None:
        """He clicked or pressed a key while a command was in progress: stop it, like the
        stop word (design note: "that is also a good way to terminate")."""
        lis = getattr(self, "listener", None)
        held, away = getattr(self, "_held_box", False), False
        self._held_box = False
        if self.is_away():
            away = True
            try:
                from . import routines
                routines.input_seen()        # ends it and shows "Welcome back."
                log.info("away mode off: he %s", "clicked" if kind == "click"
                         else "pressed a key")
            except Exception:
                log.exception("turning away mode off")
        if self.control is not None:
            if held and not away:
                self.overlay.hide()
            self.control.touched()
            return
        running = self._busy.locked() and not self._handle_done
        if (held or away) and not (running or (lis is not None and lis.state != "idle")
                                   or self.follow_up):
            if held and not away:
                self.overlay.hide()          # the held box (a timer) goes; nothing to stop
            return
        log.info("stopped: he %s while a command was in progress",
                 "clicked" if kind == "click" else "pressed a key")
        if lis is not None and lis.state == "listening":
            lis.stop_for_input()             # the mic thread drops the listen
            return
        self._heard_stop("You used the PC")

    def _heard_stop(self, by: str = "Terminate") -> None:
        """The owner's trained "terminate" (jarvis.stopword) while Jarvis is busy: the
        same hard stop as the spoken one (a design rule), but straight away, also while an
        action runs (the eyes, a dictation, several steps). Idle: nothing to stop.
        Also while the command is still being turned into text (in flight). Not once
        handle() is past its last box: "Stopping" would open the box with nothing left
        to stop and nothing to hide it (stress test 2026-11-18)."""
        if self.control is not None:
            return self.control.stop_word()
        with self._stop_lock:
            flight = self._flight
            if flight is not None:
                flight["stop"] = True
            running = self._busy.locked() and not self._handle_done
            if (flight is None and not running) or self._cancel.is_set():
                return
            log.info("stop word: stopping the command in progress")
            self._cancel.set()
            self._cut_event().set()          # a message on screen goes at once
            self._stop_box = True
            self.overlay.working("Stopping", by)
        self._watch_stop()

    def _credit_note(self, entry: dict) -> None:
        """After a command that did something: "About $2.80 of Claude credit left. Top
        up ..." when it's low or gone (design note: "give me a text warning when
        only $2 or $3 remains"). Not after a false wake, not over a question."""
        if not getattr(self, "credit_check", False) or self._pending is not None or not str(
                entry.get("outcome", "")).startswith(("done", "answered", "failed")):
            return
        try:
            from . import credit
            note, ran_out = credit.note()    # one call: an API that ran out, else low credit
        except Exception:
            log.debug("credit check failed", exc_info=True)
            return
        if note:
            if getattr(getattr(self, "brain", None), "backup", True) is None:   # no local model here
                from .spend import INSTEAD
                note = note.replace(INSTEAD["anthropic"] + ". ", "")
            log.info("credit: %s", note)
            if ran_out:
                # An API ran out (jarvis.spend). The box is the only place he sees it (no
                # Windows notification: design note), so it stays up a while,
                # in the warning colour; a new "Hey Jarvis" or "terminate" ends it.
                self._flash(note, error=True, status="Out of credit",
                            hold=self.CREDIT_NOTE_S)
            else:
                self._flash(note, reading=True)

    def _learn(self, entry: dict) -> None:
        """Tell the wake word learner how this wake ended (jarvis.wakelearn): carried out
        = a real "Hey Jarvis"; "not for me" = probably a false one; else unknown."""
        learner = getattr(self.listener, "learner", None)
        if learner is None:
            return
        out = str(entry.get("outcome", ""))
        if out == "ignored":
            label = "neg?"
        elif out.startswith(("done", "answered", "shut down")):
            # Not "asked": a question shown after a false wake proves nothing until an
            # answer leads somewhere (review 2026-11-17).
            label = "pos"
        else:
            label = None
        try:
            learner.outcome(label)
        except Exception:
            log.exception("wake learning failed")

    def _followup_on(self) -> bool:
        """[followup] enabled (on by default since 2026-12-04): answers read with
        the request they answer."""
        try:
            return bool(self.cfg.get("followup", {}).get("enabled", False))
        except Exception:
            return False

    def _pick_reply(self, text: str, meta: dict | None, pending: dict | None,
                    entry: dict) -> str | None:
        """His reply to a question that listed choices, as the choice he meant
        (jarvis.replypick: free local match first, then the AI model, which may only pick
        one of them). None when there is no list, it isn't clear, or [followup] is off.
        Logged as entry["reply_pick"] {how, n, ms, model_ms, usd}."""
        if not pending or pending.get("confirm") or not self._followup_on():
            return None
        from . import replypick
        try:
            choices = replypick.options(pending.get("question"))
            if len(choices) < 2:
                return None
            done = entry.get("reply_pick")
            if done is not None:
                # Already read for this command (a module's handler, then the lanes):
                # never a second model call for the same words.
                i = done.get("i")
                return choices[i] if isinstance(i, int) and 0 <= i < len(choices) else None
            meta = meta or {}
            # No paid call for words after an unsure wake (they may not be his).
            got = replypick.pick(pending.get("question"), choices, text, meta.get("alt"),
                                 ai=not meta.get("unsure"))
        except Exception:
            log.exception("the reply pick failed on %r", text)
            return None
        info = {k: v for k, v in replypick.LAST.items()
                if k in ("how", "n", "ms", "model_ms", "usd", "why", "model", "ask_again")}
        if got is not None:
            info["i"] = choices.index(got)
        entry["reply_pick"] = info
        return got

    def _reply_ask_again(self, text: str, pending: dict, entry: dict) -> bool:
        """The reply fits two or more of the listed choices, the hearings name different
        ones, or the model was unclear: ask the same question again (he chooses, never
        the model; design note). False when that isn't the case."""
        if not (entry.get("reply_pick") or {}).get("ask_again"):
            return False
        log.info("reply %r fits more than one choice of %r: asking again", text,
                 pending.get("question"))
        self._ask_back(text, pending.get("question") or "Which one?", pending, entry,
                       on_answer=pending.get("on_answer"))
        return True

    def _open_control(self, text: str, meta: dict, entry: dict) -> bool:
        """"Hey Jarvis, open control mode", only with [control_mode] enabled = true."""
        from . import control_mode
        if self.control is not None or self.listener is None:
            return False
        rest = ""
        if not control_mode.opens(text, meta.get("alt")):
            # "open control mode and open calculator", or a gap too short to split them:
            # the mode opens, the rest is his first request (never from an unsure wake).
            if meta.get("unsure"):
                return False
            words = str(text or "").split()
            for k in range(3, min(len(words), 6)):
                head = " ".join(words[:k])
                if control_mode.in_full(head) and control_mode.meaning(head)[0] == "start":
                    rest = re.sub(r"^(?:and|then|also)\b[ ,]*", "", " ".join(words[k:]).lstrip(" ,."),
                                  flags=re.I).strip()
                    break
            if not rest:
                return False
        elif meta.get("unsure") and not control_mode.in_full(text):
            return False                         # maybe talk: only the whole phrase counts
        self._brain_up()                         # it picks its way of talking once, here
        from . import control_start
        if control_start.comes_first(self.cfg):  # nobody has switched it on here yet
            if meta.get("unsure"):
                return False
            said = control_start.first(self)
            if said:
                self._ctx = None
                entry.update(tool="control_mode", source="rule", outcome="told what control mode is")
                self._flash(said, reading=True, full=True, hold=None if said == control_start.KEY else control_start.READ_S)
                return True
        from .control_live import ControlLive
        self._ctx = None
        entry.update(tool="control_mode", source="rule", outcome="done")
        if not isinstance(self.overlay, _BoxGate):
            self.overlay = _BoxGate(self.overlay, self)      # a stopped task's box goes nowhere
        ControlLive(self, self.listener).start()
        # Not _flash: that kept the listener deaf for the 4.5 s it showed (22 Dec 2026).
        talk = getattr(self.control, "talk", None)
        if talk is not None:
            from . import control_voice
            talk.voiceless = control_start.VOICE if control_voice.missing() else ""
        self.control.note("Control mode is on. Say \"exit control mode\" or hold Esc to end it.")
        if rest:
            c, now = self.control, time.monotonic()
            c._uid += 1
            c._do(c.session.hear(control_mode.Heard(rest, now, now, uid=c._uid, wake=True)))
        return True

    def _control_order(self, text: str, meta: dict, entry: dict) -> bool:
        """"Set the control mode limit to 300", "turn control mode off for good" (jarvis.control_start)."""
        if "control mode" not in str(text).lower() or meta.get("unsure") or meta.get("no_wake") or self.listener is None:
            return False
        from . import control_start
        what = control_start.order(text)
        if what is None or what[0] == "off" and self.control is not None:
            return False
        said = control_start.carry_out(self, what)
        entry.update(tool="control_mode", source="rule", outcome="done")
        if self.control is not None:
            self.control.note(said)
        else:
            self._flash(said, reading=True, full=True)
        return True

    def _give_way(self, name: str) -> bool:
        """Control mode, right before the action `name`: wait here while he uses the PC.
        True: the task was stopped or changed meanwhile. Outside the mode always False."""
        if self.control is None:
            return False
        self.control.before_action(name)
        return self._cancel.is_set()

    def _decide_and_act(self, text: str, hold: float, pending: dict | None,
                        entry: dict, meta: dict | None = None) -> None:
        meta = meta or {}
        if meta.get("job") is not None:          # control mode: a long job goes on where it stood
            self.control.talk.handle(text, None, entry, meta)
            return
        if commands.stop_in_request(text, self.cfg["general"].get("stop_word", "terminate")):
            self._ctx = None
            return self._stopped(text, entry)
        # "Open calculator." / "Don't open calculator.": nothing here acts on one hearing
        # alone (2026-12-25, rule 27); Claude reads both.
        held = turn.one_sided(text, meta.get("alt"))
        mode = self.cfg.get("control_mode") or {}
        if not held and (mode.get("enabled") or mode.get("offer")) and \
                self._open_control(text, meta, entry):
            return
        if not held and self._control_order(text, meta, entry):
            return
        from .agent import allowed_ahead
        rest = allowed_ahead(text)
        if rest:
            # "..., allowed allowed" in the command itself: his OK for this command,
            # asked for nothing again (design note). Never from an unsure wake,
            # nor from talk in control mode without "Hey Jarvis".
            text = rest
            alt_rest = allowed_ahead(meta.get("alt"))
            meta = dict(meta, alt=alt_rest or meta.get("alt"))
            if "control" in meta:
                meta["said_allowed"] = True      # control mode weighs it itself
            if not meta.get("unsure") and not meta.get("no_wake"):
                meta["pre_allowed"] = True
                entry["pre_allowed"] = True
                log.info("allowed in the command itself: %r", text)
        talk = getattr(self.control, "talk", None) if "control" in meta else None
        if talk is not None:
            left = talk.handle(text, pending, entry, meta)
            if left is True:
                return                           # control mode's conversation took it
            if left:                             # it did the rest: only this is still to do
                text, meta["alt"] = left, None
        early = meta.get("early")
        if early is not None:
            # Already done from the live text (jarvis.early): kept only when the final
            # words ask for exactly that, else undone here, before anything else.
            kept = early.settle(text, meta.get("alt"))
            if kept is not None:
                return self._already_done(text, *kept, entry, meta)
        timing.mark("lanes")
        mode = self.cfg["commands"].get("mode", "model")
        decided = commands.match(text, mode)
        held = turn.one_sided(text, meta.get("alt"))     # the words may have changed
        if held and decided and decided[0] == "jarvis_shutdown":
            decided = None
        elif decided is None and meta.get("alt") and not held:
            # The safety rules read the second hearing too (2026-11-18 probe: "Shut town."
            # / "Shot down." with the second hearing "Shut down." got "I can't shut down
            # the computer" and Jarvis stayed on; rule 8).
            other = commands.match(meta["alt"], "model")
            from . import relayctl, secondbrain
            if other and other[0] == "jarvis_shutdown" and secondbrain.mentions(text):
                # "Turn off second brain" with a second hearing of just "Turn off.":
                # Second Brain, never Jarvis (2026-11-19).
                other = None
            if other and other[0] == "jarvis_shutdown" and relayctl.mentions(text):
                # "Shut down Relay" with a second hearing of just "Shut down.": Relay's
                # words, never Jarvis (2026-11-28).
                other = None
            if other and (other[0] == "jarvis_shutdown" or
                          (other[0] == "answer" and "computer" in str(other[1]))):
                log.info("second hearing %r matched a safety rule", meta["alt"])
                decided = other
        answer_hit = False
        if decided is None and self._extras_on():
            # The switch-off's warning is newer than an open question: its no first (2026-12-25).
            from . import answers, routines, whenends
            if whenends.armed() and (whenends.warned() or not answers.is_cancel(text)) and \
                    whenends.match(text, meta.get("alt")) == ("ends_off", {"op": "cancel"}):
                decided = "ends_off", {"op": "cancel"}
                entry["lane"] = "feature"
                routines.drop_question()
            elif routines.counting() and routines.skips(text):    # "stop" before a scheduled routine
                decided = "routine", {"op": "skip"}
                entry["lane"] = "feature"
        if decided is None and pending and not pending.get("confirm"):
            # His answer to Jarvis's own question, decided with no model where it's clear
            # (design note: "for a lot of the follow-up questions ... it almost never
            # works", jarvis.answers): "never mind" ends it; after "Which show?" a title
            # fills the request it came from, "the one that's already open" plays it.
            from . import answers
            if answers.is_cancel(text, meta.get("alt")):
                log.info("%r: never mind to %r", text, titlemask.line(pending.get("question") or ""))
                entry.update(tool="answer_cancel", source="answer",
                             outcome="cancelled by his answer")
                self.memory.note(pending.get("request") or text, "he said never mind")
                self._ctx = None
                from . import routines
                routines.drop_question()     # its "delete it?" stayed open for a later "yes"
                self._flash("Okay, I'll leave it.")
                return
            if pending.get("fill"):
                try:
                    got = answers.fill(pending["fill"], text, meta.get("alt"))
                except Exception:
                    log.exception("the answer lane failed on %r", text)
                    got = None
                if got:
                    decided, answer_hit = got, True
                    entry["lane"] = "answer"
                    log.info("answer %r to %r -> %s %s (no model)", text,
                             pending.get("question"), *got)
        if decided is None and pending and not pending.get("confirm") and \
                not pending.get("feature") and self._followup_on():
            # His answer read WITH the request it answers (jarvis.followup, rule 61):
            # "Set Spotify audio to-" / "What volume?" / "40%" is decided as "Set Spotify
            # audio to 40%", a fresh request through every lane and check.
            from . import followup
            try:
                merged = followup.merge(pending.get("request"), pending.get("question"),
                                        text, meta.get("alt"), kinds=followup.EARLY)
            except Exception:
                log.exception("followup.merge failed on %r", text)
                merged = None
            if not merged:
                # "Which network: NBX-YL, NBX-Guest?" / "NBX YL": the choice he meant
                # (free match, else the AI model picks from the list), read with the
                # request like any answer (design note).
                choice = self._pick_reply(text, meta, pending, entry)
                if not choice and self._reply_ask_again(text, pending, entry):
                    return
                if choice:
                    said = followup.fill_choice(pending.get("request"), choice)
                    if said:
                        merged = {"kind": "option", "text": said, "alt": said}
            if merged:
                log.info("answer %r to %r read as %r (%s)", text, titlemask.line(pending.get("question") or ""),
                         merged["text"], merged["kind"])
                entry["followup"] = {"kind": merged["kind"], "said": merged["text"]}
                meta2 = dict(meta, alt=merged.get("alt"))
                return self._decide_and_act(merged["text"], hold, None, entry, meta2)
        if decided is None and self._extras_on():
            # The 2026-11-20 feature modules' fixed phrases (timers, routines, "summarize
            # this", "brief me", numbers, PC controls, phone, "tell me all commands"...):
            # internal actions, not Claude tools (jarvis.extras). Whole requests only.
            # A module waiting for his answer (a routine's "save it?") gets it first.
            from . import extras
            decided = extras.answer_pending(text)
            if decided is None and (not pending or pending.get("feature")):
                # Also the answer to a feature module's own question ("HDMI 1 or HDMI
                # 2?", "Which headphones?"): its match() knows the answer for a while.
                decided = extras.match(text, meta.get("alt"))
            if decided is None and pending and pending.get("feature"):
                # Close to one of the module's listed choices but not exact: the choice
                # he meant goes to the module's match() as if he had said it.
                choice = self._pick_reply(text, meta, pending, entry)
                if not choice and self._reply_ask_again(text, pending, entry):
                    return
                if choice:
                    decided = extras.match(choice, choice)
            if decided is not None:
                entry["lane"] = "feature"
                if decided[0] == "routine" and decided[1].get("op") == "run" and \
                        meta.get("pre_allowed") and not meta.get("unsure"):
                    # "movie time, allowed allowed": his OK for the routine's steps.
                    decided = (decided[0], dict(decided[1], pre_allowed=True))
        if pending and decided and decided[0] == "ask":
            decided = None                        # an answer, not a new vague request
        if decided and (decided[0] in self.QUIET_IF_UNSURE or
                        entry.get("lane") == "feature") and meta.get("unsure") \
                and not pending:
            # The spend / credit phrases skip the brain's "is it a request" checks: after
            # an unsure wake (maybe talk or a TV line) they stay quiet (review 2026-11-18,
            # rule 27: "how much did we spend" from a show opened the spend report).
            log.info("unsure wake: no %s for %r", decided[0], text)
            entry["model_said"] = list(decided)
            decided = ("ignore", {})
        source = "answer" if answer_hit else "rule"
        if decided is None:
            lane = getattr(self, "lane", None)
            memo_on = lane is not None and bool(lane.cfg.get("memorized"))
            # An unsure wake (maybe talk, jarvis.listener): no words until it's a request.
            self.overlay.thinking(None if meta.get("unsure") else text)
            # The basic-player fast lane (design note item 5, jarvis.fastlane): play,
            # pause, next, volume, mute, full screen, skip N seconds on YouTube, Netflix,
            # Prime Video, JioHotstar, VLC, Spotify, when the target is clear. Before the
            # context read (up to 1.5 s), which it doesn't need.
            lane_hit = None
            snap = None
            if not pending and not meta.get("unsure") and self._extras_on():
                try:
                    from . import fastlane
                    if fastlane.enabled() and not held:
                        snap = fastlane.snapshot()
                        lane_hit = fastlane.decide(text, meta.get("alt"), snap)
                        entry["fast_lane"] = dict(getattr(fastlane, "LAST", {}) or {})
                except Exception:
                    log.exception("the fast lane failed on %r", text)
                    lane_hit = None
            if lane_hit is not None:
                self._ctx = None
                entry["brain"] = "fast"
                entry["model_ms"] = 0
                log.info("heard %r -> %s %s, the fast lane", text, *lane_hit)
                decided, source = lane_hit, "fast"
            elif not pending and not meta.get("unsure"):
                # The habit lane (design note, jarvis.habits): his most common
                # commands from his own history, no model, microseconds.
                habit_hit = self._habit_lane(text, meta.get("alt"), snap, entry)
                if habit_hit is not None:
                    self._ctx = None
                    lane_name = "learned" if (entry.get("learned") or {}).get("hit") else \
                        "quick" if (entry.get("quick") or {}).get("hit") else "habit"
                    entry["brain"] = lane_name
                    entry["model_ms"] = 0
                    log.info("heard %r -> %s %s, the %s lane", text, *habit_hit, lane_name)
                    decided, source = habit_hit, lane_name
            if decided is None and not pending and not meta.get("unsure"):
                # PROTOTYPE, off unless [nearcmd] enabled (branch ambition-jarvis): a
                # misheard command repaired by sound to something he usually says; the
                # repaired words go through the same local lanes, which decide.
                near_hit = self._near_lane(text, meta.get("alt"), snap, entry)
                if near_hit is not None:
                    self._ctx = None
                    entry["brain"] = "near"
                    entry["model_ms"] = 0
                    log.info("heard %r -> %s %s, repaired by sound", text, *near_hit)
                    decided, source = near_hit, "near"
            if decided is None and not pending and not meta.get("unsure"):
                # Several parts, some local (design note, jarvis.split): local parts
                # run while Claude decides only the other parts.
                from . import split
                got = split.voice(self, text, hold, entry, meta, snap)
                if got is True:
                    return
                if got is not None:
                    self._ctx = None
                    decided, source = got, "split"
        if decided is None:
            if pending and talk is not None and self.road is None:
                # Not plainly an answer to a lane's question: Claude in control mode reads both.
                left = talk.handle(text, None, entry, dict(meta, asked=pending))
                if left is True:
                    return
                text = left or text
        if decided is None:
            timing.mark("lanes_done")            # no local lane took it
            notes = [self._context_now()]
            if self.control is not None and "control" in (meta or {}):
                notes.append(self.control.recent())
            if pending:
                notes.append(f'Earlier the user said: "{pending["request"]}". You asked: '
                             f'"{pending["question"]}". The request below is their answer; '
                             "combine both and act, keeping everything the earlier request "
                             "asked for (its screen, its app, full screen). If the answer is "
                             "just a name or title, use it as heard (from the Hindi hearing if "
                             "the English one is nonsense), even if you do not know it; do "
                             "not ask again. If the answer means the thing already open or "
                             "playing (\"the one that's open\", \"what's on my screen\", "
                             "\"continue\"), act on that one; never make up a title.")
            t0 = time.monotonic()
            context = "\n".join(n for n in notes if n) or None
            entry["context"] = context
            self._names_from_context(notes[0])
            # The fast lane (design note, speed): a plain "pause" said by
            # every hearing while exactly one thing plays: no model (~1.8 s saved).
            fast = None
            if not pending and self.cfg["commands"].get("fast_pause", False):
                fast = commands.fast_match(text, meta.get("alt"))
                if fast is not None and self._playing_count() != 1:
                    fast = None
            # Memorized commands (design note): words confirmed 3 times in this
            # situation, never contradicted, run from the store with no model at all.
            hit = None
            if fast is None and memo_on:
                hit = self._memorized(text, meta, pending, notes[0])
            if fast is not None:
                hit = fast
            down = None
            if hit is None and not self._brain_up():
                if self._cancel.is_set():
                    return self._stopped(text, entry)
                down = self._when_down(text, meta, pending, entry)
            if hit is None and down is None and self.brain is None:
                log.info("heard %r -> no rule, no model yet", text)
                entry["outcome"] = "no model"
                self._flash(f"\"{text}\"\nThe local model isn't set up yet.", error=True)
                return
            if down is not None:
                decided, source = down, "offline"
            elif hit is not None:
                decided = hit
                entry["model_ms"] = round((time.monotonic() - t0) * 1000)
                entry["brain"] = source = "fast" if fast is not None else "memorized"
                if fast is not None:
                    log.info("heard %r -> pause, the fast lane (one thing playing)", text)
            else:
                text, meta = self._near_answer(text, meta, pending, entry)
                if self._nothing_asks(text, meta, pending, entry):
                    # PROTOTYPE, off unless [askgate] enabled (branch ambition-jarvis):
                    # no command word, question, wish, name or number in any hearing:
                    # ignored here, no model call. What follows treats it exactly like
                    # an "ignore" from the model (the feature modules still get a look).
                    decided = ("ignore", {})
                    entry["brain"] = "gate"
                    entry["model_ms"] = round((time.monotonic() - t0) * 1000)
                    source = "gate"
                else:
                    decided = failed = None
                    try:
                        decided = self._ask_brain(text, meta, pending, context, entry, t0)
                    except Exception as e:
                        failed = e
                    source = "model"
                    if failed or entry.get("brain") == "none":    # "none": a game holds the backup
                        got = self._when_down(text, meta, pending, entry)
                        if got:
                            decided, source = got, "offline"
                        elif failed:
                            # Claude and the backup brain both failed (11-12 Dec 2026: 13
                            # commands lost with no outcome in the command log and only
                            # "Something went wrong" in the box). Say it plainly, keep the
                            # reason in the log row, never let it pass silently again.
                            one = self._one_hearing(text, meta, pending, entry, t0, failed)
                            if one is None:
                                self._brain_failed(text, entry, t0, failed)
                                return
                            text, decided = one
                held = turn.one_sided(text, meta.get("alt"))
                if not pending and decided and decided[0] == "remember" and \
                        self._extras_on() and not held:
                    # A rule that is really the profile setting ("remember to always pick
                    # the third profile in Netflix", 2026-11-23, saved as a note nothing
                    # read) sets it (design note: "it doesn't save").
                    from . import profiles
                    got = profiles.asks(text)
                    if got is not None:
                        entry["model_said"] = list(decided)
                        decided = got
                if not pending and decided and decided[0] in (
                        "answer", "ask", "web_search", "screen_task", "ignore") \
                        and self._extras_on() and not held:
                    # Claude can't see the feature actions (not tools): when it answered
                    # "I can't", asked back or searched for words a feature module
                    # recognises as its request, that module does it (jarvis.extras).
                    from . import extras
                    got = extras.asks(text)
                    if got is not None and not (decided[0] == "ignore" and
                                                meta.get("unsure")):
                        log.info("Claude said %s; %r is a feature request: %s",
                                 decided[0], text, got[0])
                        entry["model_said"] = list(decided)
                        decided = got
                if not pending and decided and decided[0] in (
                        "open_app", "open_place", "app_control") and self._extras_on():
                    # "Open popcorn" / "Open Cinema" reached Claude, which looked for an
                    # app or a file called that (2026-11-25 11:49): the projector and
                    # speaker scenes are a feature action Claude can't see.
                    from . import phoneir
                    got = phoneir.asks(text, meta.get("alt"))
                    if got is not None:
                        log.info("Claude said %s; %r is a phone scene", decided[0], text)
                        entry["model_said"] = list(decided)
                        decided = got
                if not pending and decided and decided[0] in (
                        "window", "app_control", "screen_task", "spotify_play", "ask",
                        "ignore", "open_app") and self._extras_on() and not held:
                    # A tab by name, closing a tab / app, "press f" that reached Claude
                    # (2026-11-26: "Go to jiyein kyu tab" became Ctrl+Tab, "Close spotify"
                    # a minimize, "Press f" a question): jarvis.wincontrol's own words.
                    try:
                        from . import wincontrol
                        got = wincontrol.asks(text) if wincontrol.enabled() else None
                    except Exception:
                        got = None
                    if got is not None:
                        log.info("Claude said %s; %r is %s", decided[0], text, got[0])
                        entry["model_said"] = list(decided)
                        decided = got
                if source == "model" and decided and (
                        decided[0] == "ignore" or entry.get("brain") == "none"):
                    one = self._one_hearing(text, meta, pending, entry, t0)
                    if one is not None:
                        entry["model_said"] = list(decided)
                        text, decided = one
                if entry.get("one_hearing"):
                    source = "one hearing"
        else:
            self._ctx = None
        if source == "model":
            if meta.get("unsure") and not pending and decided[0] in ("ask", "answer"):
                # An unsure wake (maybe talk) that isn't a request: no question back and
                # no reply, which would open a 15 s answer window (2026-11-18 probe:
                # "Ohnepixel is so funny" -> "Want me to play one of his clips?").
                from .brain import asks_jarvis
                if not asks_jarvis(text) and not asks_jarvis(meta.get("alt") or ""):
                    log.info("unsure wake, %r isn't a request: no %s", text, decided[0])
                    entry["model_said"] = list(decided)
                    decided = ("ignore", {})
            if meta.get("unsure") and not pending:
                # The screen agent can do almost anything: never after an unsure wake
                # (maybe talk; rule 27, design note).
                kept = self._drop_screen_tasks(decided)
                if kept != decided:
                    log.info("unsure wake: no screen task for %r", text)
                    entry["model_said"] = list(decided)
                    entry["unsure_drop"] = True
                    decided = kept
        timing.mark("decided")
        name, args = decided
        if talk is not None and self.road is None and self._weighed(name, args, entry):
            # Control mode: an answer to a lane's question never starts what its table wouldn't.
            log.info("control mode: %s isn't one to do at once", name)
            left = talk.handle(text, None, entry, dict(meta, asked=pending)) if pending else False
            if left is not True:
                entry["outcome"] = "failed: not done this way"
                self._flash(self.road() if self.road else "I didn't do that. Say it another way.",
                            error=True, heard=text)
            return
        # For the tools: his words (a fixed action that fails tries them on screen) and
        # whether the screen agent may run for this command at all.
        self.tools.heard = text if name != "steps" else None
        self.tools.screen_allowed = not meta.get("unsure") and self.road is None
        self.tools.agent_report = None
        entry.update(tool=name, args=args, source=source)
        log.info("heard %r -> %s %s (%s)", text, name, args, source)
        self._undo_starts(name, args)
        if name != "routine":
            from . import routines
            routines.drop_question()         # these words were no answer to it
        self._feed_second_brain(text, name, args, meta)
        if self._cancel.is_set():
            return self._stopped(text, entry)
        if name == "steps":
            return self._run_steps(text, args["steps"], hold, pending, entry, meta)

        try:
            try:
                # The spend tracker and "resume Claude / ElevenLabs" (fixed phrases,
                # jarvis.spend), "how much is local now" (jarvis.learnlocal), the
                # Guardian's answer (jarvis.guardian); every other action is tools.py's.
                plan = self._plan_for(name, args)
            except ToolError:
                # "Play / watch X" that isn't on the drives: try the videos (open Brave
                # tabs, then YouTube), as a person would (2026-11-17 bench: "play the
                # agriculture documentary" went to the drives and stopped at "not found").
                if name != "open_place" or args.get("kind") == "folder" or not re.search(
                        r"\b(play|watch|chala\w*|dekh\w*|put on|show me)\b", text.lower()):
                    raise
                name, args = "video", {"query": args.get("query", "")}
                entry.update(tool=name, args=args, fallback="not on the drives")
                log.info("not on the drives; trying videos for %r", args["query"])
                plan = self.tools.plan(name, args)
        except ToolError as e:
            entry["outcome"] = f"failed: {e}"
            self._flash(str(e), error=True, heard=text)
            self.memory.note(text, f"failed: {e}")
            return

        if name == "ignore":
            # Not meant for Jarvis (talk, half sentences, garbled text): no question back
            # and no more listening. 2026-11-17: false wakes from the owner's talking
            # turned into three "didn't catch that" questions in a row.
            entry["outcome"] = "ignored"
            if pending and not pending.get("confirm") and self._followup_on() and \
                    not entry.get("followup"):
                # Claude didn't take his pick from the choices it listed ("WHXM 1004"
                # for "Which speaker: ..., WH-1000XM4 headphones?"): read it as that
                # choice with the request, once (jarvis.followup).
                from . import followup
                try:
                    merged = followup.merge(pending.get("request"),
                                            pending.get("question"), text,
                                            meta.get("alt"), kinds=followup.LATE)
                except Exception:
                    log.exception("followup.merge failed on %r", text)
                    merged = None
                if merged:
                    log.info("ignored answer %r read as %r", text, merged["text"])
                    entry["followup"] = {"kind": merged["kind"], "said": merged["text"],
                                         "model_said": "ignore"}
                    for k in ("tool", "args"):
                        entry.pop(k, None)
                    return self._decide_and_act(merged["text"], hold, None, entry,
                                                dict(meta, alt=merged.get("alt")))
            if pending and not pending.get("kept") and \
                    time.monotonic() - pending.get("at", 0.0) <= self.ANSWER_WITHIN_S:
                # A line that isn't an answer (a TV line during the answer window) doesn't
                # use up the question: it stays, and Jarvis listens once more
                # (2026-11-18). Only once, and never past ANSWER_WITHIN_S.
                self._pending = dict(pending, kept=True)
                self.follow_up = pending["question"]
                entry["outcome"] = "ignored (question kept)"
                log.info("not an answer; still waiting for one to %r", titlemask.line(pending["question"]))
                self.overlay.message(pending["question"], status="Jarvis asks")
                return
            if entry.get("unsure_drop"):
                # A clear request after a wake that couldn't be confirmed (the wake
                # clip's check heard no "Jarvis"): say why, don't just vanish (owner
                # 2026-11-18 03:24: "it just disappeared").
                entry["outcome"] = "ignored (unsure wake: no screen task)"
                self._flash(self.UNSURE_SCREEN_NOTE, error=True)
                return
            if meta.get("strong", True) and not meta.get("unsure"):
                # Probably the owner: say so, so he knows to try again.
                self.overlay.message("Didn't catch that.", status="Jarvis")
                time.sleep(0.9)
            # Not sure it was him at all (a show, other people): just go away quietly.
            if self.control is None or not self.control.noting():   # a limit note stays up
                self.overlay.hide().wait(1.0)
            return

        timing.mark("usable")                # validated and past the checks
        if plan.ask:
            return self._ask_back(text, plan.ask, pending, entry, plan.before_ask)

        prefetch = None
        if plan.prefetch and not self.dry_run:
            prefetch = threading.Thread(target=plan.prefetch, daemon=True)
            prefetch.start()

        if name == "answer":
            reply = plan.run()
            entry["outcome"] = f"answered: {reply}"
            self.memory.note(text, f"answered: {reply}")
            # A hard-tier request ("shut down the PC", "delete...") the model said no to:
            # the restricted box (design note).
            from .brain import must_refuse
            self._flash(reply or "", reading=True,
                        restricted=True if reply and must_refuse(text) else None)
            return

        self.overlay.final(f"Claude is down. Heard: {text}" if source == "offline" else text,
                           plan.label)
        shown = time.monotonic()
        # The box shows what's about to happen; the stop word still cancels it here.
        # It stays up while the action runs (`_run_plan`), not hidden before it. The
        # smart wait (jarvis.pace, owner's 2026-11-18 02:12 default): no wait for what
        # one word undoes (pause, full screen, volume), a short one for starting
        # something, the full hold for the rest and after an unsure wake.
        before, linger = self._pace(name, args, meta, hold)
        before = pace.local_now(name, before, entry.get("source"))
        if self._cancel.wait(before):
            return self._stopped(text, entry)
        if prefetch:
            prefetch.join(timeout=4)
        self._give_way(name)
        if self._cancel.is_set():
            return self._stopped(text, entry)

        if plan.shutdown:
            entry["outcome"] = "shut down"
            self.memory.note(text, "shut down")
            self.shutdown()
            return
        if self._starts_media(name, args, plan):
            # Something new is about to play: pause what was turned down first (exactly
            # what plays, before the new one starts in the same app), sound back up.
            entry["paused_first"] = True
            self.end_duck(pause=True, wait=True)
        elif name == "screen_task":
            self._before_screen_task(args, entry)
        self._note_start(name, args)
        t_act = time.monotonic()
        result = self._run_plan(plan, text, linger=linger, shown_at=shown)
        # How long the action itself took, for the next speed pass (2026-11-24: the log
        # had the brain's time only).
        entry["act_ms"] = round((time.monotonic() - t_act) * 1000)
        self._take_agent_report(entry)
        if isinstance(result, Failed):
            # It didn't reach the goal: one more go another way (2026-11-18 17:30).
            name, args, plan, result = self._second_try(text, name, args, plan, result,
                                                         entry, meta)
            if self._cancel.is_set():
                return self._stopped(text, entry)
        if isinstance(result, Confirm):
            # An easier-tier action (a chat message, a setting, a like...): ask first.
            return self._ask_confirm(text, result, entry, meta)
        if isinstance(result, Question):
            # The action found out it needs to ask (e.g. Netflix open, but not on a show).
            return self._ask_back(text, result.text, pending, entry,
                                  on_answer=getattr(result, "on_answer", None))
        if isinstance(result, Failed):
            # Still not done after the second try: say so plainly, learn nothing from it.
            entry["outcome"] = f"failed: {result}"
            self.memory.note(text, f"failed: {result}")
            self._flash(str(result), error=True, reading=len(str(result).split()) > 6)
            return
        entry["outcome"] = "done" + (f": {result}" if isinstance(result, str) and result else "")
        if self._resume_after(name, args, result):
            entry["resumed"] = True
        self.memory.note(text, f"failed: {result}" if self._screen_failed(entry)
                         else plan.label or name)
        self._ran(text, name, args, meta, did=plan.label)
        if isinstance(result, str) and result:
            # The spend list, credit and "how much is local" answers are read, not
            # glanced at (jarvis.spend, jarvis.learnlocal); those two lists never cut off.
            # More than a few words is read, not glanced at (design note:
            # "it just showed me some text very fast").
            self._flash(result, **self._red(entry, own_failure(name, args, result)), reading=name in ("spend", "api_resume", "credit",
                                                 "local_progress", "guardian", "agents", "stocks") or
                        len(result.split()) > 6,
                        full=name in ("spend", "local_progress", "guardian", "agents", "stocks")
                        or (entry.get("lane") == "feature" and
                            (len(result) > 160 or "\n" in result)))

    @staticmethod
    def _feed_second_brain(text: str, name: str, args: dict, meta: dict) -> bool:
        """Design note: "whatever I say to Jarvis while we are running this gets also
        fed to you". Every command Jarvis acts on goes to Second Brain as a "heard" line
        while it runs: the words as decided, not a false wake ("ignore"), not an unsure
        wake, not "terminate" (returned before this), not an "allowed, allowed" reply (its
        own path). Its own ask / implement write their own lines. Free when it isn't
        running (a cached check, no file, no thread); the write is on its own thread."""
        if name == "ignore" or meta.get("unsure"):
            return False
        from . import secondbrain
        names = [s.get("tool") for s in args.get("steps") or []] if name == "steps" else [name]
        if any(n in secondbrain.TOOLS for n in names):
            return False
        try:
            return secondbrain.feed(text)
        except Exception:
            log.debug("second brain feed failed", exc_info=True)
            return False

    def _when_down(self, text: str, meta: dict, pending: dict | None,
                   entry: dict) -> tuple | None:
        """Claude can't decide: a plain request the lanes on this PC know (jarvis.offline).
        Never for an answer, an unsure wake, talk without "Hey Jarvis" or control mode's
        own rules."""
        if pending or meta.get("unsure") or meta.get("no_wake") or self.road is not None \
                or not self._extras_on():
            return None
        from . import offline
        got = offline.decide(text, meta.get("alt"))
        if got:
            log.info("Claude is down: %r -> %s %s from the local lanes", text, *got)
            entry["brain"] = "offline"
        return got

    # What one clean hearing alone may do: things one word undoes. Never closing, typing,
    # a search or a message.
    ONE_HEARING = {"window", "primary_monitor", "media", "volume", "open_app", "phone_scene"}

    def _one_hearing(self, text: str, meta: dict, pending: dict | None, entry: dict,
                     t0: float, err: Exception | None = None) -> tuple | None:
        """The last resort (2026-12-25): the brain failed, wasn't allowed to answer or
        ignored the words. One hearing can be a whole command while the other is garbage
        ("Pause" / "Boss!"), and every lane needs both. Each hearing goes through the
        local lanes alone. (its words, the action) when only one is a command, or both
        are the same one. Never after an unsure wake, for an answer, in control mode or
        with safety-tier words in either hearing."""
        alt = str(meta.get("alt") or "")
        if not alt.strip() or alt == text or pending or meta.get("unsure") or \
                meta.get("no_wake") or not meta.get("strong", True) or "control" in meta or \
                self.road is not None or self._cancel.is_set():
            return None
        try:
            from . import confirm, fastlane, selflearn, split
            from .brain import talks_to_others
            both = [text, alt]
            if not all(selflearn.safe_words(h) for h in both) or \
                    any(talks_to_others(h) for h in both) or turn.one_sided(text, alt):
                return None
            snap = fastlane.snapshot() if self._extras_on() and fastlane.enabled() else None
            hits = []
            for h in both:
                got = split._local(self, h, None, snap, typed=False)
                if got is split._ABORT:
                    return None
                if got is not None:
                    hits.append((h, *got))
            if not hits:
                return None
            words, (name, args), lane = hits[0]
            if name not in self.ONE_HEARING or args.get("action") == "close" or \
                    any(o[1] != (name, args) and not (name == "media" and confirm.same_action(
                        name, args, *o[1])) for o in hits[1:]):
                return None
            if err is None and entry.get("brain") != "none" and \
                    selflearn.word_count(selflearn.phrase(words)) < 2:
                return None              # Claude heard "Play." and "Later.": maybe a TV line
            nums = {v for v in args.values() if isinstance(v, int)}
            for h in both:
                said = {int(d) for d in selflearn._digits(selflearn.phrase(h))}
                if selflearn.misfit(h, name, args) or nums and said and not nums & said:
                    return None          # the hearings differ in the number
        except Exception:
            log.exception("trying each hearing alone failed on %r", text)
            return None
        if err is not None:
            entry["model_ms"] = round((time.monotonic() - t0) * 1000)
            entry["brain_error"] = f"{type(err).__name__}: {str(err)[:200]}"
        entry["one_hearing"] = {"words": words, "after": "failed" if err is not None else
                                entry.get("brain")}
        entry["brain"] = "one hearing"
        if lane == "feature":
            entry["lane"] = "feature"
        log.info("one clean hearing %r of %r -> %s %s", words, both, name, args)
        return words, (name, args)


    def _brain_failed(self, text: str, entry: dict, t0: float, err: Exception) -> None:
        """The model step raised: record why in the command log row and say so in the
        box (red), instead of the generic "Something went wrong"."""
        entry["model_ms"] = round((time.monotonic() - t0) * 1000)
        entry["brain"] = "failed"
        entry["brain_error"] = f"{type(err).__name__}: {str(err)[:200]}"
        entry["outcome"] = "error: the brain failed"
        log.exception("the brain failed on %r", text)
        if self.road is not None:
            return self._flash(self.road(), error=True, heard=text)
        why = "I couldn't decide this: Claude and the backup brain both failed. Nothing was done."
        if getattr(getattr(self, "brain", None), "backup", True) is None:     # no backup brain here
            from .cloud_brain import trouble
            why = trouble(err) or "Claude didn't answer, so nothing was done. Say it again."
        self._flash(f'"{text}"\n{why}', error=True)

    def _already_done(self, text: str, hit: tuple, label: str, entry: dict,
                      meta: dict) -> None:
        """The final words of a command that jarvis.early already carried out: the box,
        the log and the memory as for any local command, nothing done twice."""
        name, args = hit
        self._ctx = None
        entry.update(tool=name, args=args, source="fast", brain="fast", model_ms=0,
                     outcome="done")
        for m in ("decided", "usable", "dispatch", "done"):
            timing.mark(m)
        timing.returned(None, False)
        log.info("heard %r -> %s %s, already done", text, name, args)
        self._feed_second_brain(text, name, args, meta)
        self.overlay.final(text, label)
        self.memory.note(text, label)
        self._ran(text, name, args, meta, did=label)
        self._linger(time.monotonic(), self._pace(name, args, meta, self.cfg["overlay"][
            "hold_ms"] / 1000)[1])
        self.overlay.hide()

    def _ask_brain(self, text: str, meta: dict, pending: dict | None, context: str | None,
                   entry: dict, t0: float) -> tuple:
        """Claude (or the backup brain) decides; a routine he gave a time never runs now."""
        from . import routineclock
        decided = self._brain_says(text, meta, pending, context, entry, t0)
        return routineclock.claude_ran_now(decided, text, meta.get("alt")) or decided

    def _brain_says(self, text: str, meta: dict, pending: dict | None, context: str | None,
                    entry: dict, t0: float) -> tuple:
        """What it answered; the command log gets who and how long."""
        early = meta.get("early")
        if early is not None and not pending and not meta.get("unsure"):
            # Asked while he was finishing (jarvis.early): the answer to these very words.
            got = early.take(text, meta, self._cancel)
            if got is not None:
                if self.control is not None and meta.get("no_wake"):
                    self.control.used_early()    # a used answer, "ignore" too, counts
                entry["model_ms"] = round((time.monotonic() - t0) * 1000)
                entry["brain"] = self.brain.last_source = "claude"
                return got
            if self._cancel.is_set():
                return "ignore", {}              # stopped while waiting: never asked again
        if self.control is not None and meta.get("no_wake"):
            if not self.control.may_ask():
                return "ignore", {}
            self.control.called_without_wake()   # its price joins the month's
        self._brain_up()                     # one part of several comes here directly
        looked, self._looked = self._looked, None
        if looked is not None:
            self.brain.looked = looked           # read since his last word (prefetch_state)
        decided = self.brain.decide(text, self.memory, context=context,
                                    alt=meta.get("alt"), answering=bool(pending),
                                    hindi=meta.get("hindi") or None,
                                    last=self._last_for_brain(),
                                    # rule 75 part B: a sure wake with a plain request
                                    # is trusted by has_evidence (2026-11-27)
                                    # In control mode words that read as a request on
                                    # their own count as much (2026-12-22).
                                    sure=not (meta.get("unsure") or
                                              meta.get("no_wake") and not meta.get("asks")))
        entry["model_ms"] = round((time.monotonic() - t0) * 1000)
        entry["brain"] = getattr(self.brain, "last_source", "local")   # claude / local
        if entry["brain"] == "local":
            timing.retry("backup")
        # Did this command load the backup brain, why and how long (backup_loaded,
        # backup_load_ms, backup_why; design note: it loads only when needed).
        facts = getattr(self.brain, "last_backup", None)
        entry.update(facts if isinstance(facts, dict) else {})
        if getattr(self.brain, "last_route", "direct") == "fallback" \
                and entry["brain"] == "claude":
            entry["claude_route"] = "fallback"     # via the Cloudflare gateway route
        return decided

    # ---- learning from confirmed commands (design note: "do 2,4") ------------

    LEARN_AFTER_S = 35.0     # a command's retry window (confirm.RETRY_S, 30 s) is over
    LEARN_POLL_S = 5.0       # how often the learning thread looks
    REPLAY_QUIET_S = 60.0    # no idle replay this soon after a command (its log lines
    #                          must not sit next to a real command's)
    MEDIA_CHECK_S = 1.2      # after a play / pause: when Windows' media list is read

    def _memorized(self, text: str, meta: dict, pending: dict | None,
                   now: str | None) -> tuple | None:
        """The store's answer for these words in this situation, or None (jarvis.learnlocal
        .LocalLane.lookup: both hearings the same words, never after an unsure wake or for
        an answer, never a screen task, chat, either safety tier, several steps or a
        setting)."""
        lane = getattr(self, "lane", None)
        if lane is None or pending or meta.get("unsure"):
            return None
        from .brain import taught_first
        if taught_first(text, meta.get("alt")):
            return None                  # his rule came later: Claude reads it
        try:
            hit = lane.lookup(text, meta.get("alt"), now, unsure=bool(meta.get("unsure")),
                              answering=bool(pending))
        except Exception:
            log.exception("memorized lookup failed; asking the brain")
            return None
        if hit is not None:
            log.info("memorized: %r -> %s %s (no model)", text, hit[0], hit[1])
        return hit

    def _local_plan(self, name: str, args: dict):
        """"How much is local now" (commands.py, always on), else None."""
        if name != "local_progress":
            return None
        from . import learnlocal
        return learnlocal.plan(name, args, getattr(self, "lane", None),
                               write=not getattr(self, "dry_run", False))

    # ---- the 2026-11-20 feature modules (jarvis.extras, jarvis.apphooks) --------------

    def _extras_on(self) -> bool:
        """The feature modules are on only after _startup enabled them (never in tests
        that build an App by hand)."""
        if not getattr(self, "extras_on", False):
            return False
        from . import extras
        return extras.enabled()

    road = None      # control mode, while Claude can't be reached: road(tool, args) -> why it isn't done, or ""

    @staticmethod
    def _weighed(name: str, args: dict, entry: dict) -> bool:
        """Does control mode's own table stop this, or one step of it? (The password lane asks by itself.)"""
        from . import control_gate
        steps = [(s.get("tool"), s.get("args") or {}) for s in args.get("steps", [])] if name == "steps" else \
            [(name, args)]
        return any(n != "password" and control_gate.tool(n, a, feature=entry.get("lane") == "feature") is not None
                   for n, a in steps)

    def _plan_for(self, name: str, args: dict):
        """The Plan for any decided action: the spend tracker and "resume Claude /
        ElevenLabs" (jarvis.spend), "how much is local now" (jarvis.learnlocal), the
        Guardian's answer (jarvis.guardian), the feature modules (jarvis.extras); every
        other action is tools.py's."""
        from .spend import plan as spend_plan
        from .guardian import plan as guardian_plan
        from .guided import REFUSED, refuses
        if refuses(name, args):
            raise ToolError(REFUSED)             # his guided mic test runs: safe list only
        if self.road is not None and self.road(name, args):
            raise ToolError(self.road(name, args))
        plan = spend_plan(name, args) or self._local_plan(name, args) or \
            guardian_plan(name, args)
        if plan is None and self._extras_on():
            from . import extras
            plan = extras.plan(name, args)
        return plan or self.tools.plan(name, args)

    # ---- prototypes, all off by default (branch ambition-jarvis) -------------------------

    def _near_lane(self, text: str, alt: str | None, snap, entry: dict) -> tuple | None:
        """[nearcmd]: the two hearings repaired by sound to a phrase he usually says, then
        decided by the same local lanes as any words (fixed phrases, feature modules, fast
        lane, habits / learnt fixes / quick lane). None when it is off, when nothing he
        says sounds like this, or when no local lane takes the repaired words (then the
        model gets his words exactly as heard, as before)."""
        try:
            from . import nearcmd
            if not (nearcmd.enabled() or nearcmd.shadowing()):
                return None
            from .agent import hard_request
            if hard_request(text) or (alt and hard_request(alt)):
                return None                   # the hard tier is refused as before, never repaired
            say = nearcmd.repair(text, alt)
            entry["near"] = dict(nearcmd.LAST)
            if not say:
                return None
            hit = commands.match(say, self.cfg["commands"].get("mode", "model"))
            if hit is not None and hit[0] in ("jarvis_shutdown", "answer"):
                return None                   # never a safety phrase from repaired words
            if hit is None and self._extras_on():
                from . import extras, fastlane
                if not extras.waiting():
                    hit = extras.match(say, say)
                    if hit is not None:
                        entry["lane"] = "feature"
                if hit is None and fastlane.enabled():
                    hit = fastlane.decide(say, say, snap if snap is not None
                                          else fastlane.snapshot())
            if hit is None:
                hit = self._habit_lane(say, say, snap)
            if hit is None:
                entry["near"]["why"] = "no local lane takes the repaired words"
                return None
            entry["near"]["decided"] = [hit[0], hit[1]]
            return hit
        except Exception:
            log.exception("the near lane failed on %r", text)
            return None

    def _near_answer(self, text: str, meta: dict, pending: dict | None,
                     entry: dict) -> tuple[str, dict]:
        """[nearcmd] answers: his answer to a question that lists options ("Which speaker:
        A, B, C?") read as the option it sounds like or the one he counted ("the second
        one"). The model then gets the option's own words instead of the mishearing.
        Unchanged when off, when no question waits or when no option is clear."""
        try:
            if not pending or pending.get("confirm") or pending.get("on_answer"):
                return text, meta
            from . import nearcmd
            if not nearcmd.enabled():
                return text, meta
            opt = nearcmd.answer(text, meta.get("alt"), pending.get("question"))
            if not opt:
                return text, meta
            entry["near"] = {"answer": opt, "heard": text}
            return opt, dict(meta, alt=opt, hindi=None)
        except Exception:
            log.exception("reading the answer %r failed", text)
            return text, meta

    def _nothing_asks(self, text: str, meta: dict, pending: dict | None,
                      entry: dict) -> bool:
        """[askgate]: True when no hearing carries anything a request needs, so the model
        isn't asked. False when it is off, for an answer to Jarvis's question, or when
        unsure in any way."""
        try:
            from . import askgate
            if not (askgate.enabled() or askgate.shadowing()):
                return False
            drop = askgate.nothing_asks(text, meta.get("alt"), meta.get("hindi"),
                                        pending=bool(pending))
            entry["askgate"] = dict(askgate.LAST)
            return drop
        except Exception:
            log.exception("the ask gate failed on %r", text)
            return False

    def _habit_lane(self, text: str, alt: str | None, snap, entry: dict | None = None,
                    source: str = "voice") -> tuple | None:
        """His habit for these words (jarvis.habits), else None. Never while a feature
        module waits for his answer; the caller already skips answers and unsure wakes.
        The command log row gets "habit": {hit, ms, why...}."""
        try:
            from . import habits, quicklane, selflearn
            if not habits.enabled() and not quicklane.enabled() and not selflearn.enabled():
                return None
            from .brain import taught_first
            if turn.one_sided(text, alt):
                return None
            if taught_first(text, alt):
                # Learnt before he taught the rule: Claude decides, with his rules.
                if entry is not None:
                    entry["habit"] = {"hit": None, "why": "a rule he taught"}
                log.info("habit lane: %r is in a rule he taught: Claude decides", text)
                return None
            waiting = False
            if self._extras_on():
                from . import extras
                waiting = extras.waiting()
            if not waiting and quicklane.enabled():
                # A named song from one of his lists (design note: "Hardcode it").
                # Before habits: they learnt these words as a search of all Spotify.
                from . import playlists
                hit = playlists.decide(text, alt)
                if hit is not None:
                    if entry is not None:
                        entry["quick"] = {"hit": [hit[0], hit[1]], "kind": "playlist",
                                          "why": ""}
                    log.info("quick lane: %r -> %s %s", text, hit[0], hit[1])
                    return hit
            hit = None
            if habits.enabled():
                hit = habits.decide(text, alt, snap, waiting=waiting, source=source)
                if entry is not None:
                    entry["habit"] = {k: v for k, v in habits.LAST.items()
                                      if v is not None or k == "hit"}
            if hit is None and not waiting and selflearn.enabled():
                # Fixes learnt from his retries (jarvis.selflearn, design note:
                # "updating it in its rules automatically so that the next time it
                # doesn't mess that up"): a failed command's words -> what then worked.
                hit = selflearn.decide(text, alt, source=source)
                if entry is not None:
                    entry["learned"] = {k: v for k, v in selflearn.LAST.items()
                                        if v is not None or k == "hit"}
            if hit is None and not waiting and quicklane.enabled():
                # Common shapes with one right answer ("full screen Brave", "shift
                # Spotify to the third monitor", "open settings", "search X"), no model
                # (design note: "make it even faster ... without losing any
                # quality"; jarvis.quicklane).
                hit = quicklane.decide(text, alt)
                if entry is not None:
                    entry["quick"] = dict(quicklane.LAST)
                if hit is not None:
                    log.info("quick lane: %r -> %s %s (%.2f ms)", text, hit[0], hit[1],
                             quicklane.LAST.get("ms", 0.0))
            return hit
        except Exception:
            log.exception("the habit lane failed on %r", text)
            return None

    def _local_lanes(self, text: str) -> tuple | None:
        """The fast lane, then the habit lane, for typed words (his Telegram chat) and a
        routine's steps: one hearing, the live snapshot."""
        snap = None
        if self._extras_on():
            try:
                from . import extras, fastlane
                if extras.waiting():
                    return None
                if fastlane.enabled():
                    snap = fastlane.snapshot()
                    hit = fastlane.decide(text, None, snap)
                    if hit is not None:
                        return hit
            except Exception:
                log.exception("the fast lane failed on %r", text)
        return self._habit_lane(text, None, snap, source="typed")

    def _decide_words(self, text: str) -> tuple:
        """(name, args) for a command's words, the way a spoken one is decided (fixed
        safety phrases, the feature modules, then the brain), without running it. For a
        routine's steps and his Telegram chat (jarvis.apphooks)."""
        from .tools import ToolError
        mode = self.cfg["commands"].get("mode", "model")
        decided = commands.match(text, mode)
        if decided is None and self._extras_on():
            from . import extras
            decided = extras.match(text, None)
        if decided is None:
            # Typed words (Telegram) and routine steps: the fast lane and the habit lane
            # too, before Claude (design note: Telegram's "Next" x5 each took Claude
            # ~2 s).
            decided = self._local_lanes(text)
        if decided is None:
            # Several parts, some local (jarvis.split): Claude decides only the others.
            from . import split
            decided = split.words(self, text)
        if decided is None:
            if not self._brain_up():
                raise ToolError("The brain isn't ready yet.")
            entry: dict = {}
            decided = self._ask_brain(text, {}, None, None, entry, time.monotonic())
            if decided and decided[0] in ("answer", "ask", "web_search", "ignore") and \
                    self._extras_on():
                from . import extras
                decided = extras.asks(text) or decided
        if decided[0] == "jarvis_shutdown":
            raise ToolError("Shutting me down only works when you say it.")
        return decided

    def _run_decided(self, name: str, args: dict, text: str, source: str,
                     pre_allowed: bool = False):
        """Run one decided action inside the command already in progress (no new box
        flow): every plan's own checks apply; an easier-tier Confirm runs only with his
        "allowed, allowed" for the whole command (pre_allowed), else it comes back."""
        from .tools import Confirm, Failed, Question
        if name in ("ignore",):
            return None
        if name == "steps":
            out, failed = [], False
            for st in args.get("steps", []):
                # Claude's steps are {"tool", "args"} dicts; unpacking one gave its keys
                # ("tool", "args") and every multi-step Telegram / routine command failed
                # with a KeyError (2026-11-21 21:20 "Play the last tab which is prime
                # video"). (name, args) pairs still work.
                if isinstance(st, dict):
                    step_name, step_args = st.get("tool"), dict(st.get("args") or {})
                else:
                    step_name, step_args = st
                r = self._run_decided(step_name, step_args, text, source, pre_allowed)
                if isinstance(r, (Confirm, Question)):
                    return r
                if r:
                    out.append(str(r))
                    failed = failed or isinstance(r, Failed)
            # One step that failed: the command failed (it was learnt as a success and got
            # the "worked" buttons on Telegram, 2026-12-22).
            return Failed(" ".join(out)) if failed else " ".join(out)
        plan = self._plan_for(name, args)
        if plan.ask:
            return Question(plan.ask)
        if plan.shutdown:
            return None
        if plan.prefetch:
            plan.prefetch()
        result = plan.run()
        n = 0
        while isinstance(result, Confirm) and pre_allowed and n < self.PRE_ALLOWED_MAX:
            log.info("%s: %r allowed ahead", source, titlemask.line(result.question))
            result = result.resume()
            n += 1
        return result

    def _run_nested(self, text: str, source: str = "routine", pre_allowed: bool = False):
        """A routine's step (jarvis.routines through apphooks.run_command): decided and
        run inside the routine's own command."""
        from .tools import ToolError
        if self._cancel.is_set():
            return None
        try:
            name, args = self._decide_words(text)
        except ToolError as e:
            return str(e)
        log.info("%s step %r -> %s %s", source, text, name, args)
        try:
            return self._run_decided(name, args, text, source, pre_allowed)
        except ToolError as e:
            return str(e)

    def _answer_module(self, text: str, pending: dict, entry: dict, meta: dict) -> bool:
        """His answer to a feature module's question (tools.Question.on_answer). False when
        the module says the words aren't its answer (they then run as a new command)."""
        from .tools import Confirm, Failed, Question
        self.tools.screen_allowed = not meta.get("unsure")       # not the asking command's
        try:
            result = pending["on_answer"](text)
        except Exception:
            log.exception("a feature module's answer failed on %r", text)
            result = Failed(self.WENT_WRONG)
        if result is None:
            # Close to one of the choices the question listed but not exact ("NBX YL"
            # for "NBX-YL"): the choice he meant, then the module's own answer handler.
            choice = self._pick_reply(text, meta, pending, entry)
            if not choice and self._reply_ask_again(text, pending, entry):
                entry["answering"] = pending.get("question")
                entry.update(tool="answer_to_module", source="module")
                return True
            if choice:
                try:
                    result = pending["on_answer"](choice)
                except Exception:
                    log.exception("a feature module's answer failed on %r", choice)
                    result = Failed(self.WENT_WRONG)
        if result is None:
            return False
        entry["answering"] = pending.get("question")
        entry.update(tool="answer_to_module", source="module")
        if isinstance(result, Question):
            self._ask_back(text, result.text, pending, entry,
                           on_answer=getattr(result, "on_answer", None))
        elif isinstance(result, Confirm):
            self._ask_confirm(text, result, entry, meta)
        elif isinstance(result, Failed):
            entry["outcome"] = f"failed: {result}"
            self._flash(str(result), error=True, reading=True)
        else:
            entry["outcome"] = "done" + (f": {result}" if result else "")
            if result:
                self._flash(result, reading=len(str(result).split()) > 6,
                            full=len(str(result)) > 160 or "\n" in str(result))
            else:
                self.overlay.hide()
        return True

    def hold_until_input(self, owner=True) -> None:
        """Keep the box that's up until his own key press or click (a timer that ended,
        design note); jarvis.inputwatch is armed for it. owner: whose box it is."""
        self._held_box, self._held_mark = owner, self.overlay.boxes

    _held_mark = None

    def held_by(self):
        """The owner of the held box on screen; None without one, or once another box
        replaced it."""
        held = getattr(self, "_held_box", False)
        return held if held and self.overlay.boxes == self._held_mark else None

    def is_away(self) -> bool:
        """Away mode ("I'm leaving", jarvis.routines): "Hey Jarvis" is ignored until his
        own key press or click (the voice check is off, rule 3)."""
        if not self._extras_on():
            return False
        try:
            from . import routines
            return bool(routines.is_away())
        except Exception:
            return False

    def _forward_away(self, text: str) -> None:
        """While he is away, a box message also goes to his Telegram chat (owner
        2026-11-20; jarvis.telegram_link filters codes and passwords)."""
        if not text or not self.is_away():
            return
        try:
            from . import telegram_link
            telegram_link.forward(text)
        except Exception:
            log.debug("telegram forward failed", exc_info=True)

    def _learn_after(self, entry: dict) -> None:
        """A command was logged: the learning thread relabels once its retry window is
        over; a media play / pause gets its own check (cheap: flags and one thread)."""
        if not entry.get("heard") or entry.get("source") == "wake":
            return
        self._learn_last = time.time()
        self._learn_dirty = True
        try:
            self._check_media(entry)
        except Exception:
            log.debug("media check failed", exc_info=True)

    def _check_media(self, entry: dict) -> None:
        """After a media play / pause that ran: does Windows' media list show it happened?
        Logged as "check: ok ..." / "check: no ..." for the labels (jarvis.confirm). Its
        own thread, ~1 s later; real starts only (_media_checks), never in dry runs."""
        if not getattr(self, "_media_checks", False) or getattr(self, "dry_run", False):
            return
        args = dict(entry.get("args") or {})
        if entry.get("tool") != "media" or args.get("action") not in ("pause", "play") \
                or entry.get("source") not in ("model", "rule", "memorized", "habit", "learned", "quick") \
                or not str(entry.get("outcome", "")).startswith("done"):
            return

        seen = timing.later()                    # its answer goes in the timing record

        def work() -> None:
            time.sleep(self.MEDIA_CHECK_S)
            try:
                from .confirm import media_check
                from .media import shared
                sessions = shared().sessions()
                ok = media_check("media", args, sessions)
            except Exception:
                log.debug("media check failed", exc_info=True)
                seen(None)
                return
            seen(ok)
            if ok is None:
                return
            # App kinds only, never titles: a title can hold any word ("failed").
            from .learnlocal import _kind
            want = str(args.get("app") or "")
            kinds = sorted({_kind(s.label()) for s in sessions if s.matches(want)} - {""})
            log.info("check: %s media %s (%s)", "ok" if ok else "no", args["action"],
                     ", ".join(kinds) or "?")

        threading.Thread(target=work, daemon=True, name="media-check").start()

    def _learn_busy(self) -> bool:
        """Jarvis is in use (for the idle replay): listening, deciding, running, asking,
        sound turned down, or a command in the last REPLAY_QUIET_S."""
        lis = getattr(self, "listener", None)
        return bool(self._busy.locked() or self._pending is not None
                    or self._flight is not None or self._duck is not None
                    or (lis is not None and getattr(lis, "state", "idle") != "idle")
                    or time.time() - self._learn_last < self.REPLAY_QUIET_S)

    def _start_learning(self) -> None:
        """The store, the memorized lane and the idle replay ([learn] in config.toml).
        Real starts only (tests never call _startup)."""
        learn = dict(self.cfg.get("learn") or {})
        if not learn.get("enabled", True):
            log.info("learning: off ([learn] enabled = false)")
            return
        try:
            from . import learnlocal
            self.lane = learnlocal.LocalLane(DATA_DIR, learn)
        except Exception:
            log.exception("learning didn't start")
            self.lane = None
            return
        self._learn_dirty = True                 # label what the last session left
        threading.Thread(target=self._learn_loop, daemon=True, name="learning").start()
        log.info("learning: on (memorized answers %s, local first %s)",
                 "on" if self.lane.cfg.get("memorized") else "off",
                 "on" if self.lane.cfg.get("local_first") else "off")

    def _start_habits(self) -> None:
        """The habit lane (design note, jarvis.habits): on with [habits] enabled;
        data/habits.json rebuilt from the logs now and as new commands come in, on its
        own low-priority thread, never during a command (a dry run reads it, never
        writes it). Real starts only (tests never call _startup)."""
        cfg = dict(self.cfg.get("habits") or {})
        try:
            # The quick lane (jarvis.quicklane, 2026-11-24) shares the habit lane's hook.
            from . import quicklane
            quicklane.enable(bool((self.cfg.get("quick") or {}).get("enabled", True)),
                             names=lambda: [a["Name"] for a in self.tools._apps],
                             outputs=lambda: [n for n, _ in self.tools.output_devices()])
            log.info("quick lane: %s", "on" if quicklane.enabled() else "off")
            # His habits as context (jarvis.patterns, 2026-11-24), saved in data/.
            from . import patterns
            patterns.enable(bool((self.cfg.get("patterns") or {}).get("enabled", True)))
        except Exception:
            log.exception("the quick lane didn't start")
        try:
            # Fixes learnt from his retries (jarvis.selflearn, 2026-11-27), same hook.
            from . import selflearn
            selflearn.enable(dict(self.cfg.get("learned") or {}), write=not self.dry_run)
            log.info("learnt fixes: %s", "on, %d" % len(selflearn.store().fixes)
                     if selflearn.enabled() and selflearn.store() else "off")
        except Exception:
            log.exception("the learnt-fix lane didn't start")
        try:
            # Prototypes, off by default (branch ambition-jarvis): [nearcmd], [askgate].
            from . import askgate, nearcmd
            nearcmd.enable(dict(self.cfg.get("nearcmd") or {}))
            askgate.enable(dict(self.cfg.get("askgate") or {}))
            if nearcmd.enabled() or nearcmd.shadowing() or askgate.enabled() \
                    or askgate.shadowing():
                log.info("prototypes: nearcmd %s, askgate %s",
                         "on" if nearcmd.enabled() else "shadow" if nearcmd.shadowing()
                         else "off",
                         "on" if askgate.enabled() else "shadow" if askgate.shadowing()
                         else "off")
        except Exception:
            log.exception("the prototype lanes didn't start")
        try:
            from . import habits
            habits.enable(cfg)
            if not habits.enabled():
                log.info("habits: off ([habits] enabled = false)")
                return

            def busy() -> bool:
                hooks = getattr(self, "hooks", None)
                return hooks.busy() if hooks is not None else self._busy.locked()
            habits.start(busy=busy, write_file=not self.dry_run)
            tab = habits.table()
            log.info("habits: on, %d habits from %s", len(tab) if tab else 0,
                     (tab.built if tab else "") or "no table yet")
        except Exception:
            log.exception("the habit lane didn't start")

    def _learn_loop(self) -> None:
        while not self._stopping and self.lane is not None:
            time.sleep(self.LEARN_POLL_S)
            try:
                self._learn_step()
            except Exception:
                log.exception("learning: couldn't refresh the store")

    def _learn_step(self, now: float | None = None) -> bool:
        """One look: relabel and recount (lane.refresh, ~0.3 s for 200 commands) once a
        command's retry window is over and Jarvis is idle; never during a command.
        Returns whether it refreshed."""
        lane = self.lane
        now = time.time() if now is None else now
        if lane is None or not self._learn_dirty or now - self._learn_last < self.LEARN_AFTER_S:
            return False
        lis = getattr(self, "listener", None)
        if self._busy.locked() or (lis is not None and getattr(lis, "state", "idle") != "idle"):
            return False
        self._learn_dirty = False
        t = time.monotonic()
        lane.refresh(write=not self.dry_run)
        from collections import Counter
        counts = (dict(Counter(i.label for i in lane.items)),
                  sum(len(v) for v in lane.memo.values()),
                  tuple(lane.route.get("local_first") or ()))
        if counts != getattr(self, "_learn_counts", None):
            self._learn_counts = counts
            log.info("learning: %s; memorized %d; local first %s (%.1f s)",
                     ", ".join(f"{k} {v}" for k, v in sorted(counts[0].items())) or "nothing",
                     counts[1], list(counts[2]) or "none", time.monotonic() - t)
        return True

    _early = None            # what main() started loading before this app was built
    _brain_starting = None   # the thread that gets the AI model ready at a start

    def _brain_up(self) -> bool:
        """The AI model is there. The mic opens before it is (2026-12-25), so a first command
        that needs it waits here for the start to finish, or until "terminate"."""
        t = self._brain_starting
        while self.brain is None and t is not None and t.is_alive() and \
                not self._cancel.is_set():
            t.join(0.1)
        return self.brain is not None

    def _start_replay(self) -> None:
        """Replay confirmed commands through the backup brain while he's away (owner
        2026-11-18 02:12: "Automatically when idle"; jarvis.idlereplay). Only with the
        on-demand backup (brain.backup_loader): it loads, answers and unloads it through
        that loader, so there's never a second local model; real commands win
        (BackupBusy), and a game (a design rule) stops it."""
        lane = getattr(self, "lane", None)
        loader = getattr(self.brain, "backup_loader", None)
        if lane is None or loader is None or not lane.cfg.get("auto_replay", True):
            log.info("local replay: off (%s)", "no learning" if lane is None else
                     "no on-demand backup brain" if loader is None else "auto_replay = false")
            return
        from . import brain as brain_mod
        from . import idlereplay
        path = Path(str(getattr(loader, "cfg", {}).get("model_path") or ""))
        if not path.is_absolute():
            path = ROOT / path
        cb = idlereplay.CallbackLoader(
            load=lambda: loader.load("replay"),
            decide=lambda text, **kw: loader.decide(text, None, why="replay", **kw),
            unload=loader.release,
            model_name=lambda: loader.model_name,
            need_mb=lambda: idlereplay.model_need_mb(path),
            is_loaded=loader.is_loaded)
        self.replayer = idlereplay.IdleReplay(
            lane, cb, busy=self._learn_busy, needed=loader.needed,
            gaming=lambda: bool(brain_mod.gaming()), write=not self.dry_run)
        self.replayer.start()
        log.info("local replay: on (when you're away %d min, through %s)",
                 int(float(lane.cfg.get("replay_away_s", 600)) // 60), loader.model_name)

    # ---- the command just before, and names he said ------------------------------------

    CORRECT_WITHIN_S = 120.0     # brain.FOLLOW_S: details for it too (2026-11-18)

    def _ran(self, text: str, name: str, args: dict, meta: dict | None = None,
             did: str | None = None) -> None:
        """An action ran: keep it for corrections, and learn the names in it. did: what
        it says it did ("Volume 80% (was 24%)"), for "change it back"."""
        self._last_cmd = {"tool": name, "args": dict(args or {}), "heard": text,
                          "at": time.monotonic(), "did": did or ""}
        try:
            self._learn_names(text, name, args or {}, (meta or {}).get("alt"))
        except Exception:
            log.debug("couldn't learn names", exc_info=True)

    def _last_for_brain(self) -> dict | None:
        """The last command, if it ran under CORRECT_WITHIN_S ago ("no, I meant X")."""
        last = getattr(self, "_last_cmd", None)
        if not last:
            return None
        age = time.monotonic() - last["at"]
        if age > self.CORRECT_WITHIN_S:
            return None
        return {"tool": last["tool"], "args": last["args"], "heard": last["heard"],
                "age": round(age, 1), "did": last.get("did", "")}

    _NAME_KIND = {"youtube_open": "YouTube channel", "youtube_play": "YouTube",
                  "video": "YouTube", "pick_video": "YouTube channel",
                  "spotify_play": "Spotify", "netflix_open": "Netflix show"}

    def _learn_names(self, text: str, name: str, args: dict, alt: str | None) -> None:
        """Names both hearings agreed on (2026-11-18): a name heard the same way twice
        was said, and the brain is shown it next time so a mishearing can be fixed."""
        from .brain import agreed_name
        if name == "steps":
            for st in args.get("steps", []):
                self._learn_names(text, st.get("tool", ""), st.get("args") or {}, alt)
            return
        kind = self._NAME_KIND.get(name)
        query = str(args.get("query") or args.get("title") or "")
        if not kind or not query or not alt:
            return
        if name == "spotify_play" and args.get("kind") in ("artist", "album", "playlist"):
            kind = f"Spotify {args['kind']}"
        good = agreed_name(query, text, alt)
        if good and self.memory.add_name(good, kind):
            log.info("learnt the name %r (%s)", good, kind)

    def _names_from_context(self, now: str | None) -> None:
        """The artist of the Spotify track that is playing, as a name he listens to."""
        m = re.search(r"Playing: [^.]*?Spotify \((.+?) - ", now or "")
        if m and hasattr(self.memory, "add_name"):
            try:
                if self.memory.add_name(m.group(1).strip(), "Spotify artist"):
                    log.info("learnt the name %r (Spotify artist)", m.group(1).strip())
            except Exception:
                log.debug("couldn't learn the artist", exc_info=True)

    def _starts_media(self, name: str, args: dict, plan) -> bool:
        """Is this about to play something new while the sound is turned down?"""
        return (self._duck is not None and name in self.STARTS_MEDIA and bool(plan.label)
                and not (name == "media" and args.get("action") not in ("play", "play_pause"))
                and not (name in self._PLAYING_OPS and
                         (args.get("op") or "play") not in self._PLAYING_OPS[name])
                and not (name == "open_place" and not plan.label.startswith("▶")))

    @staticmethod
    def _undo_starts(name: str, args) -> None:
        """A command starts: "undo that" is about this one from now on, also when it fails or
        is stopped (2026-12-25: it undid the volume change before it)."""
        from . import stage
        if name == "steps" and any(s.get("tool") in stage.ACTIONS and
                                   (s.get("args") or {}).get("which") == "back"
                                   for s in (args or {}).get("steps") or []):
            return                           # one of them needs what was before it
        if name not in ("ignore", "answer", "ask") and not (name in stage.ACTIONS and (
                (args or {}).get("which") == "back" or stage.moved())):
            stage.forget()

    def _note_start(self, name: str, args) -> None:
        """An open command is about to run: "close it" will mean only a window new since now."""
        if self.control is None:
            return
        try:
            from . import wincontrol
            wincontrol.note_start(name, args)
        except Exception:
            log.debug("couldn't note the windows before the command", exc_info=True)

    def _run_steps(self, text: str, steps: list[dict], hold: float, pending: dict | None,
                   entry: dict, meta: dict | None = None) -> None:
        """Two or more actions from one request, in the order asked (design note
        21:13: "exit full screen and play the second video" only exited full screen).
        The box shows all of them, stays up through all of them, and shows any messages
        at the end. A step that needs to ask: the ones before it run, then it asks."""
        plans, steps = [], moves_what_opened(steps)
        for st in steps:
            try:
                # _plan_for: a step may be a feature action too ("open Prime Video and
                # type Hunger Games": jarvis.typer's type_text, 2026-11-21).
                plans.append((st["tool"], st["args"], self._plan_for(st["tool"], st["args"])))
            except ToolError as e:
                entry["outcome"] = f"failed: {e}"
                self._flash(str(e), error=True, heard=text)
                self.memory.note(text, f"failed: {e}")
                return
        label = "  ·  then  ".join(p.label for _, _, p in plans if p.label)
        self.overlay.final(text, label)
        shown = time.monotonic()
        before, linger = self._pace("steps", {"steps": steps}, meta, hold)
        if self._cancel.wait(before):
            return self._stopped(text, entry)
        notes, failed_steps, red_steps = [], 0, 0
        for i, (name, args, plan) in enumerate(plans):
            self._give_way(name)
            if self._cancel.is_set():
                return self._stopped(text, entry)
            if plan.ask:
                return self._ask_back(text, plan.ask, pending, entry, plan.before_ask)
            if plan.shutdown:
                entry["outcome"] = "shut down"
                self.memory.note(text, "shut down")
                self.shutdown()
                return
            if self._starts_media(name, args, plan):
                entry["paused_first"] = True
                self.end_duck(pause=True, wait=True)
            elif name == "screen_task":
                self._before_screen_task(args, entry)
            log.info("step %d of %d: %s %s", i + 1, len(plans), name, args)
            self._note_start(name, args)
            result = self._run_plan(plan, text, hide=False)      # hidden after the last
            self._take_agent_report(entry)
            if isinstance(result, Failed):
                rest = [(n, a) for j, (n, a, _p) in enumerate(plans) if j != i]
                name, args, plan, result = self._second_try(text, name, args, plan, result,
                                                             entry, meta, hide=False, others=rest)
                if self._cancel.is_set():
                    return self._stopped(text, entry)
            if isinstance(result, Confirm):
                result = self._run_given(text, result, entry, meta)
                if self._cancel.is_set():
                    return self._stopped(text, entry)
            if isinstance(result, Confirm):
                # The steps before it ran; this one waits for "allowed, allowed" (the
                # steps after it are dropped: the owner can ask for them again).
                return self._ask_confirm(text, result, entry, meta)
            if isinstance(result, Question):
                return self._ask_back(text, result.text, pending, entry,
                                      on_answer=getattr(result, "on_answer", None))
            if isinstance(result, str) and result:
                notes.append(result)
                if isinstance(result, Failed):
                    failed_steps += 1
                red_steps += isinstance(result, Failed) or own_failure(name, args, result)
        entry["outcome"] = ("failed" if failed_steps else "done") + (
            f": {' / '.join(notes)}" if notes else "")
        self.memory.note(text, label or "steps")
        self._ran(text, "steps", {"steps": steps}, {"alt": entry.get("heard_2")})
        if notes:
            self._flash(" ".join(notes), **self._red(entry, red_steps))
        else:
            self._linger(shown, linger)
            self.overlay.hide()

    SLOW_S = 0.5            # an action running longer than this shows "Working on it"

    def _second_try(self, text: str, name: str, args: dict, plan, failed: Failed,
                    entry: dict, meta: dict | None = None, hide: bool = True, others=()):
        """The action said it did NOT reach the goal (tools.Failed): show "Thinking...",
        ask Claude for ONE different approach (jarvis.second_try: Sonnet, told what was
        tried and how it failed), and run that through the same checks as any command
        (sanity_check inside `decide`, Tools.plan's validation, the screen agent's safety
        tiers and confirmations). At most one retry; if that fails too, or there is
        nothing else to try, the first failure's words stay (design note).
        Returns (name, args, plan, result) of what ran last. A stop word ends it at once."""
        from . import progress, second_try
        same = (name, args, plan, failed)
        if self.road is not None or getattr(self, "dry_run", False) or self._cancel.is_set() or \
                not (getattr(self.brain, "client", None) is not None):
            return same
        label = plan.label or text
        progress.set_sink(lambda st, msg=None: self.overlay.working(st, msg or label))
        timing.retry("second_try")
        try:
            progress.say(second_try.THINKING, label)
            box: dict = {}

            def think() -> None:
                try:
                    box["out"] = second_try.decide(self.brain, text, name, args, failed,
                                                   alt=(meta or {}).get("alt"), others=others)
                except Exception:
                    log.exception("second try: deciding failed")
            t = threading.Thread(target=think, daemon=True, name="second-try")
            t.start()
            while t.is_alive():
                if self._cancel.wait(0.1):
                    return same                       # "terminate": the caller stops
                t.join(0.05)
        finally:
            progress.set_sink(None)
        picked = box.get("out")
        entry["second_try"] = {"first": {"tool": name, "args": args, "said": str(failed)},
                               "model": second_try.MODEL,
                               "second": ({"tool": picked[0], "args": picked[1]}
                                          if picked else None)}
        if not picked:
            log.info("second try: nothing different to try for %r", text)
            return same
        name2, args2 = picked
        if name2 == "screen_task" and (meta or {}).get("unsure"):
            log.info("unsure wake: no screen task from the second try for %r", text)
            return same                      # rule 27, as for the first action
        if self.control is not None and "control" in (meta or {}) and self._weighed(name2, args2, {}):
            return same
        try:
            plan2 = self.tools.plan(name2, args2)
        except ToolError as e:
            log.info("second try: %s %s isn't valid (%s)", name2, args2, e)
            entry["second_try"]["error"] = str(e)
            return same
        if plan2.shutdown:
            return same
        if plan2.ask:
            return name2, args2, plan2, Question(plan2.ask)
        log.info("second try for %r: %s %s (the first said %r)", text, name2, args2,
                 str(failed))
        if name2 == "screen_task":
            self._before_screen_task(args2, entry)
        self.overlay.working("Trying another way", plan2.label or text)
        if self._give_way(name2):
            return same
        result2 = self._run_plan(plan2, text, hide=hide)
        self._take_agent_report(entry)
        entry["tool"], entry["args"] = name2, args2
        entry["second_try"]["said"] = str(result2) if isinstance(result2, str) else None
        if isinstance(result2, Failed):
            result2 = Failed(f"I tried twice and it didn't work. {result2}",
                             list(failed.tried) + list(result2.tried), result2.reason)
        return name2, args2, plan2, result2

    def _run_plan(self, plan, text: str, hide: bool = True, linger: float = 0.0,
                  shown_at: float | None = None):
        """Run the action with the island still up. After SLOW_S it says "Working on it"
        (and whatever the action reports through jarvis.progress, e.g. "Looking at the
        screen" while the eyes work) until the action ends (design note:
        "While it runs, it has to keep showing me that it's thinking about it or working
        on it. Otherwise, I don't know when it has stopped"). Hides it at the end,
        unless a message or question comes back to show instead. linger: the box stays
        up at least this long from shown_at, so an action that needed no wait doesn't
        flash past (jarvis.pace)."""
        from . import progress
        lock, finished = threading.Lock(), threading.Event()
        label = plan.label or text

        reported = threading.Event()          # the action said something itself

        def show(status: str, msg: str | None = None) -> None:
            with lock:                        # never after the action ended
                if not finished.is_set():
                    self.overlay.working(status, msg or label)

        def report(status: str, msg: str | None = None) -> None:
            reported.set()
            show(status, msg)

        def slow() -> None:
            # Not over what the action already shows (the screen agent's "Say
            # 'terminate' to stop" came first and was replaced after 0.5 s).
            if not finished.wait(self.SLOW_S) and not reported.is_set():
                show("Working on it")
        result = None
        progress.set_sink(report)
        threading.Thread(target=slow, daemon=True).start()
        try:
            timing.mark("usable")
            timing.mark("dispatch")
            result = None if self.dry_run else plan.run()
            timing.returned(result, isinstance(result, Failed))
        finally:
            timing.mark("done", last=True)
            with lock:
                finished.set()
            progress.set_sink(None)
            if hide and not ((isinstance(result, str) and result) or
                             isinstance(result, (Question, Confirm))):
                if shown_at is not None:
                    self._linger(shown_at, linger)
                self.overlay.hide()
            timing.mark("closed", last=True)
        return result

    # ---- the smart wait (jarvis.pace) --------------------------------------------------

    def _pace(self, name: str, args: dict, meta: dict | None, hold: float) -> tuple[float, float]:
        """(seconds to wait before acting, least seconds the box stays up). The smart wait
        is on unless [learn] smart_wait = false (then the old full hold, no linger)."""
        if not ((getattr(self, "cfg", None) or {}).get("learn") or {}).get("smart_wait", True):
            return hold, 0.0
        try:
            if name == "steps":
                return pace.for_steps(args.get("steps") or [], meta, hold)
            return pace.timing(name, args, meta, hold)
        except Exception:
            log.debug("pace failed; using the full hold", exc_info=True)
            return hold, 0.0

    def _linger(self, shown_at: float, linger: float) -> None:
        """Keep the box up until `linger` seconds after it showed the action. A second
        "Hey Jarvis" or "terminate" (the cut event) ends it at once."""
        if self.control is not None and self.control.more_waits():
            return
        left = pace.linger_left(shown_at, time.monotonic(), linger)
        if left > 0 and not self._superseded():
            self._cut_event().wait(left)

    # ---- the screen agent and the owner's "allowed, allowed" (2026-11-18) ----------------

    CONFIRM_WITHIN_S = 30.0         # "allowed, allowed" must come this soon after the ask

    @staticmethod
    def _drop_screen_tasks(decided: tuple) -> tuple:
        """The decision without its screen tasks (after an unsure wake)."""
        name, args = decided
        if name == "screen_task":
            return ("ignore", {})
        if name != "steps":
            return decided
        kept = [s for s in args.get("steps", []) if s.get("tool") != "screen_task"]
        if len(kept) == len(args.get("steps", [])):
            return decided
        if not kept:
            return ("ignore", {})
        if len(kept) == 1:
            return (kept[0]["tool"], kept[0]["args"])
        return ("steps", {"steps": kept})

    def _before_screen_task(self, args: dict, entry: dict) -> None:
        """A screen task runs for a while: what "Hey Jarvis" turned down comes back up
        first (paused first if the task starts something playing), so nothing stays at
        15% for minutes."""
        if self._duck is None:
            return
        plays = bool(re.search(r"\b(play|watch|start|put on|resume)\b",
                               str(args.get("goal", "")).lower()))
        if plays:
            entry["paused_first"] = True
        self.end_duck(pause=plays, wait=True)

    def _take_agent_report(self, entry: dict) -> None:
        """What the screen agent did (goal, done, steps, cost, what it asked), for the
        command log."""
        rep = getattr(self.tools, "agent_report", None)
        if isinstance(rep, dict):
            entry.setdefault("agent", []).append(rep)
            self.tools.agent_report = None
            log.info("screen task: %s", rep)

    @staticmethod
    def _screen_failed(entry: dict) -> bool:
        """Did the screen task that ran last say it did not get there? (It answers in plain
        words then too, so the text alone looks like any other answer.)"""
        reps = [r for r in entry.get("agent") or [] if isinstance(r, dict)]
        return bool(reps) and not reps[-1].get("done") and not reps[-1].get("asks")

    def _red(self, entry: dict, failed=False) -> dict:
        """_flash's words for a result that didn't get there: red, like any other failure
        (2026-12-25: a failed step, confirmed action or screen task looked like a success)."""
        return {"error": True} if failed or self._screen_failed(entry) else {}

    def _answer_window(self, seconds: float | None) -> None:
        """How long the listener waits for an answer: `seconds` for "allowed, allowed",
        back to the usual 15 s with None (the listener reads cfg["stt"] each time)."""
        stt = self.cfg.setdefault("stt", {})
        if seconds is None:
            if "_answer_timeout_was" in stt:
                stt["answer_timeout"] = stt.pop("_answer_timeout_was")
            return
        stt.setdefault("_answer_timeout_was", stt.get("answer_timeout", 15.0))
        stt["answer_timeout"] = float(seconds)

    def _control_gives(self, text: str, confirm, entry: dict, meta: dict | None) -> bool:
        """Is his spoken command in control mode the OK by itself (design note)? Only
        for the ordinary kinds (agent.CONTROL_OK) his own words name (agent.words_fit),
        never after an unsure wake, never for "close everything", and never for a command
        from Telegram (no meta["control"])."""
        from . import agent, wincontrol
        if self.control is None or meta is None or "control" not in meta or \
                meta.get("unsure") or getattr(confirm, "kind", "") not in agent.CONTROL_OK \
                or wincontrol.closes_all(text):
            return False
        said = f"{text}. {meta.get('alt') or ''}"
        if not agent.words_fit(confirm.kind, said, confirm.question):
            return False
        if confirm.kind == "close" and not entry.get("answering") and not \
                wincontrol.says_close(said):
            return False                    # Claude chose to close; his words didn't
        hears = [h for h in (text, str((meta or {}).get("alt") or "")) if h.strip()]
        if confirm.kind == "close" and not all(
                self._close_words(h) for h in hears if wincontrol.says_close(h)):
            return False                    # "close the drawer", "close the window it's cold"
        if confirm.kind == "type" and not (
                all(agent.types_as_command(h) for h in hears) and
                agent.typed_text_in_words(said, confirm.question)):
            return False                    # typing only on a sentence that starts as a command
        if confirm.kind == "close" and not self._may_close(text, confirm, meta):
            return False
        line = getattr(getattr(meta.get("gen"), "task", None), "uid", 0)
        if confirm.kind == "close" and line and wincontrol.unnamed_close(said) and \
                line == self._bare_close_line:
            log.info("control mode: the same spoken line already closed a window")
            return False                    # early and final hearing of one line: one close
        used = meta["pre_allowed_used"] = meta.get("pre_allowed_used", 0) + 1
        if used > self.PRE_ALLOWED_MAX:
            return False
        log.info("control mode: his command is the OK for %r", titlemask.line(confirm.question))
        recheck = getattr(confirm, "recheck", None)
        if confirm.kind == "close" and recheck is not None and meta.get("no_wake"):
            resume = confirm.resume        # checked again at the moment the key goes
            def _resume_if_still_his(*a, **k):
                if not recheck():
                    log.info("control mode: the window changed, not closing %r", titlemask.line(confirm.question))
                    return "I didn't close it: the window changed."
                return resume(*a, **k)
            confirm.resume = _resume_if_still_his
        if confirm.kind == "close" and line and wincontrol.unnamed_close(said):
            self._bare_close_line = line
        confirm.given = True
        entry["confirmed"], entry["confirm_asked"] = "control mode", confirm.question
        return True

    _bare_close_line = 0           # the utterance whose bare close was given (one per line)

    _CLOSE_FILL = frozenset({"please", "jarvis", "ok", "okay", "hey", "now", "yaar", "bro", "can",
                             "you", "could", "would", "kindly", "just", "karo", "kar", "do"})

    @classmethod
    def _close_words(cls, said: str) -> bool:
        """Is one hearing of his words a close to run without a question: the WHOLE sentence
        a bare close ("close it", "close that window", "band karo", with polite words), or
        a close naming an open window or program ("close notepad", "close the downloads
        folder")? "Close the drawer" and "close the window it's cold" ask."""
        from . import wincontrol
        got = wincontrol.match(said)
        if got and got[0] == "close_thing" and got[1].get("what") in (
                "it", "app", "tab", "folder", "several"):
            return True
        ok, seen = wincontrol._NO_NAME - {"other"} | cls._CLOSE_FILL, False
        for part in re.split(r"[.,;:!?]+|\b(?:and|then|aur|phir)\b", (said or "").lower()):
            t = wincontrol._norm(part)
            if not t:
                continue
            if wincontrol.quit_talk(t):
                return False
            m = wincontrol._CLOSES.search(t) or wincontrol._HI_CLOSES.search(t)
            if m:
                seen = True
                t = t[:m.start()] + " " + t[m.end():]
            if not set(t.split()) <= ok:
                return False
        return seen

    def _may_close(self, text: str, confirm, meta: dict) -> bool:
        """Never a call that's on. "Close it" / "close the window" may be talk in the room:
        only after "Hey Jarvis", or for the window his own last command dealt with."""
        from . import wincontrol
        if self._in_call() and wincontrol.ends_call(self.listener.pc_sound.call_app(),
                                                    confirm.question):
            return False
        said = text if wincontrol.says_close(text) else str(meta.get("alt") or "")
        rec = meta.get("front0")
        if wincontrol.unnamed_close(said):
            now = wincontrol.front_moved(rec)       # not the window he saw when he began
            if now:
                confirm.question = f"{confirm.question} (In front now: {now}.)"
                log.info("control mode: the front window changed since he began: asking")
                return False
        if re.search(rf"\b{re.escape(whichbrowser.text('Close Brave with all'))} (?:\d+|its) tabs\b",
                     confirm.question):
            return False                            # a whole browser window: always ask
        front = rec["hwnd"] if rec and rec.get("ok") else 0
        if not meta.get("no_wake") or wincontrol.is_his_last(said=said, front=front):
            return True
        return not wincontrol.unnamed_close(said) and wincontrol.names_it(said, confirm.question)

    def _run_given(self, text: str, result, entry: dict, meta: dict | None):
        """One step's Confirm that control mode gives the OK for, done right here, so the
        steps after it still run. Any other Confirm comes back as it is."""
        while self.road is None and isinstance(result, Confirm) and self._control_gives(text, result, entry, meta):
            self._give_way("confirmed")
            if self._cancel.is_set():
                return None
            result = self._run_plan(Plan(result.question.rstrip("?"), result.resume), text,
                                    hide=False)
            self._take_agent_report(entry)
        return result

    def _ask_confirm(self, text: str, confirm, entry: dict, meta: dict | None = None) -> None:
        """Ask for "allowed, allowed" before an easier-tier action; listen for it without
        the wake word (the same path as Jarvis's questions, 20 s). Never after an unsure
        wake: nothing was done yet, and the reply could never count (a design rule), so the
        command goes quietly (review 2026-11-18: "like this video" asked a question that
        always ended "Not confirmed")."""
        meta = meta if meta is not None else {}
        if self.road is not None:
            entry["outcome"] = f"failed: {self.road()}"
            return self._flash(self.road(), error=True, heard=text)
        talk = getattr(self.control, "talk", None) if "control" in meta else None
        if talk is not None and talk.asks(text, confirm, entry, meta):
            return
        if self._control_gives(text, confirm, entry, meta):
            return self._run_confirmed(text, text, confirm, entry, meta)
        if meta.get("pre_allowed") and not meta.get("unsure"):
            used = meta.get("pre_allowed_used", 0) + 1
            meta["pre_allowed_used"] = used
            if used <= self.PRE_ALLOWED_MAX:
                log.info("allowed ahead: %r", titlemask.line(confirm.question))
                entry["confirmed"], entry["confirm_asked"] = True, confirm.question
                return self._run_confirmed(text, text, confirm, entry, meta)
        if (meta or {}).get("unsure"):
            log.info("unsure wake: not asking to confirm %r", titlemask.line(confirm.question))
            entry["outcome"] = "ignored (unsure wake: needs a clear Hey Jarvis to confirm)"
            entry["confirm_dropped"] = confirm.question
            self.overlay.hide()
            return
        question = f"{confirm.question} Say 'allowed, allowed'."
        self._pending = {"request": text, "question": question, "confirm": confirm,
                         "rounds": 1, "at": time.monotonic()}
        entry["outcome"] = f"asked to confirm: {confirm.question}"
        entry["confirm_asked"] = confirm.question
        self.memory.note(text, f"asked to confirm: {confirm.question}")
        log.info("asking to confirm: %r", titlemask.line(confirm.question))
        self._answer_window(float((self.cfg.get("agent") or {}).get("confirm_listen_s", 20)))
        self.overlay.message(question, status="Jarvis asks")
        self.follow_up = question

    def _answer_confirm(self, text: str, pending: dict, entry: dict,
                        meta: dict | None = None) -> None:
        """His reply to "... Say 'allowed, allowed'": only that (twice, a separate reply,
        in time, not after an unsure wake) runs the one action; anything else cancels."""
        from .agent import confirmed_by
        meta = meta or {}
        self._answer_window(None)
        confirm = pending["confirm"]
        entry["answering"] = pending["question"]
        entry["confirm_reply"] = text
        if commands.says_stop(text, self.cfg["general"].get("stop_word", "terminate")):
            entry["confirmed"] = False
            return self._stopped(text, entry)
        late = time.monotonic() - pending.get("at", 0.0) > self.CONFIRM_WITHIN_S
        # The main hearing must say it; the second one only backs up an allow-like main
        # hearing (review 2026-11-18: "Hello? Hello?" / "Allowed. Allowed." confirmed).
        ok = not late and not meta.get("unsure") and confirmed_by(text, meta.get("alt"))
        entry["confirmed"] = ok
        if not ok and not late and not meta.get("unsure") and pending.get("rounds", 1) < 2 \
                and self._sounds_allowed(text, meta.get("alt")):
            # Something like it, misheard ("Cloud allowed." / "Cloud and all.", 2026-11-23
            # 19:59; "Hello, hello." / "An hour aloud.", 2026-11-18 16:01): ask once more
            # instead of cancelling (design note). It still only counts as said.
            log.info("confirmation unclear (%r): asking once more", text)
            entry["outcome"] = "unclear: asked again"
            question = f"I didn't catch that. {confirm.question} Say 'allowed, allowed'."
            self._pending = dict(pending, rounds=2, at=time.monotonic(), question=question)
            self._answer_window(float((self.cfg.get("agent") or {}).get("confirm_listen_s",
                                                                          20)))
            self.overlay.message(question, status="Jarvis asks")
            self.follow_up = question
            return
        if not ok:
            why = "too late" if late else "not 'allowed, allowed'"
            log.info("confirmation %s (%r): nothing done", why, text)
            entry["outcome"] = f"not confirmed ({why})"
            self.memory.note(pending["request"], "not confirmed: nothing done")
            self._flash("Not confirmed, so I didn't do it.")
            return
        log.info("confirmed: %r", titlemask.line(confirm.question))
        return self._run_confirmed(text, pending["request"], confirm, entry, meta)

    # A reply that sounds like "allowed, allowed" but wasn't heard as it: one more try.
    _ALLOWED_LIKE = re.compile(r"\b(?:allow\w*|aloud|a ?loud|loud|cloud|clouds|a ?lot|allot\w*|"
                               r"hello|hallo|all ?of|alright|all right|alone|allah|and all|"
                               r"a low|i love|the lord)\b", re.I)

    def _sounds_allowed(self, text: str, alt: str | None) -> bool:
        from .answers import is_cancel
        if is_cancel(text) or re.search(r"\b(?:no|don'?t|do not|stop|cancel|nahi)\b",
                                        (text or "").lower()):
            return False
        words = re.findall(r"[a-z']+", (text or "").lower())
        if not words or len(words) > 5:
            return False
        return any(self._ALLOWED_LIKE.search(h or "") for h in (text, alt))

    PRE_ALLOWED_MAX = 4      # OKs one "..., allowed allowed" command can use (each step)

    def _run_confirmed(self, said: str, request: str, confirm, entry: dict,
                       meta: dict) -> None:
        """The OK'd action: after his separate "allowed, allowed", or given ahead in the
        command itself (meta["pre_allowed"])."""
        entry["tool"], entry["source"] = "confirmed", "owner"
        plan = Plan(("" if getattr(confirm, "given", False) else "Allowed  ·  ") +
                    confirm.question.rstrip("?"), confirm.resume)
        self.overlay.final(said, plan.label)
        self._give_way("confirmed")
        if self._cancel.is_set():
            return self._stopped(said, entry)
        if self._duck is not None:
            self.end_duck(pause=False, wait=True)
        if self.control is not None and "control" in meta:
            done, result = self.control.through_door(confirm.question, lambda: self._run_plan(plan, request))
            if not done:
                entry["outcome"] = "not done: he spoke first"
                self.memory.note(request, "not done: he said something else first")
                return self._flash("I didn't do it: you said something else first. Say it again if you want it.")
        else:
            result = self._run_plan(plan, request)
        self._take_agent_report(entry)
        if isinstance(result, Confirm):
            return self._ask_confirm(request, result, entry, meta)
        if isinstance(result, Question):
            return self._ask_back(request, result.text, None, entry)
        if isinstance(result, Failed) or self._screen_failed(entry):
            # Remembered as sent, the brain later told him it was (2026-12-22).
            entry["outcome"] = f"failed (confirmed): {result or 'not done'}"
            self.memory.note(request, f"failed after 'allowed': {result or 'not done'}")
        else:
            entry["outcome"] = "done (confirmed)" + (
                f": {result}" if isinstance(result, str) and result else "")
            self.memory.note(request, f"done after 'allowed': {confirm.question}")
        if not isinstance(result, Failed):
            # 2026-12-25: "undo" is about this now, not about windows moved before it.
            self._ran(request, "confirmed", {}, meta, did=confirm.question)
        if isinstance(result, str) and result:
            self._flash(result, **self._red(entry, isinstance(result, Failed)))

    def _ask_back(self, text: str, question: str, pending: dict | None, entry: dict,
                  before=None, on_answer=None) -> None:
        """Show a question and listen for the answer (no wake word needed). on_answer: a
        feature module's own answer handler (tools.Question.on_answer, 2026-11-20)."""
        rounds = pending["rounds"] + 1 if pending else 1
        if rounds > 2 and on_answer is None:
            entry["outcome"] = "gave up asking"
            self.memory.note(text, "gave up asking")
            self._flash("I still didn't get that. Try the whole request again.", reading=True)
            return
        self._pending = {"request": pending["request"] if pending else text,
                         "question": question, "rounds": rounds, "at": time.monotonic()}
        if on_answer is not None:
            self._pending["on_answer"] = on_answer
        else:
            # "Which show?" / "What should I put on Netflix?": his answer fills the request
            # it came from with no model (jarvis.answers, 2026-11-24).
            try:
                from . import answers
                slot = answers.slot_for(question, self._pending["request"])
            except Exception:
                log.exception("couldn't read the question %r", question)
                slot = None
            if slot:
                self._pending["fill"] = slot
        if entry.get("lane") == "feature" or (pending or {}).get("feature"):
            self._pending["feature"] = True   # a feature module asked: its answers too
        entry["outcome"] = f"asked: {question}"
        self.memory.note(text, f"asked: {question}")
        log.info("asking back: %r", question)
        if before is not None and not self.dry_run:
            try:
                before()                     # e.g. bring Netflix up, then ask which show
            except Exception:
                log.warning("couldn't get ready for the question", exc_info=True)
        self.overlay.message(question, status="Jarvis asks")
        self.follow_up = question            # the listener keeps listening, no wake word

    RESUME_WITHIN_S = 60.0
    ANSWER_WITHIN_S = 40.0          # an answer to Jarvis's question must come this soon
    VIDEO_APPS = {"youtube", "netflix", "video player"}

    def _resume_after(self, name: str, args: dict, result) -> bool:
        """"Hey Jarvis" paused the video so Jarvis could hear (a design rule). If the command
        that follows only changes how that video plays (full screen, skip, captions),
        carry on playing it afterwards (2026-11-17: "play the YouTube video after doing
        full screen"). Not after anything else, and never if something already plays."""
        paused_at, self._wake_paused_at = self._wake_paused_at, 0.0
        if self.dry_run or name != "app_control" or args.get("app") not in self.VIDEO_APPS \
                or not paused_at or time.monotonic() - paused_at > self.RESUME_WITHIN_S \
                or (isinstance(result, str) and result and "already" not in result):
            return False
        pc = getattr(self.listener, "pc_sound", None)
        time.sleep(0.8)                     # e.g. "next video" starts playing by itself
        if pc is None or pc.media_playing():
            return False
        paused, self._wake_paused = self._wake_paused, None
        if not paused:
            return False                    # nothing known was paused: no media key
        try:
            from .media import shared
            if shared().resume(paused):
                log.info("resumed %s", ", ".join(s.label() for s in paused))
                return True
        except Exception:
            log.warning("couldn't resume through media sessions", exc_info=True)
        return False

    WENT_WRONG = "Something went wrong, so that may not be done."   # the why is in the log
    CREDIT_NOTE_S = 12.0    # "Claude credit ran out ..." stays this long (design note)
    RESTRICTED_S = 3.5      # a refused request's red box stays this long (design note)
    UNSURE_SCREEN_NOTE = ("I wasn't sure I heard \"Hey Jarvis\", so I didn't do that on "
                          "screen. Say it again.")

    @staticmethod
    def _playing_count() -> int:
        """How many of Windows' media sessions play now (the fast pause lane); -1 if
        unknown. VLC isn't in that list, so with only VLC playing this is 0."""
        try:
            from .media import shared
            return sum(1 for x in shared().sessions() if x.playing)
        except Exception:
            log.debug("media sessions unreadable for the fast lane", exc_info=True)
            return -1

    def _flash(self, text: str, error: bool = False, heard: str | None = None,
               reading: bool = False, status: str = "Jarvis",
               hold: float | None = None, restricted: bool | None = None,
               full: bool = False) -> None:
        """Show a message, wait long enough to read it (or `hold` seconds), then hide. A
        second "Hey Jarvis" or "terminate" ends the wait at once: it holds _busy, and a
        plain sleep made the new command wait up to 8 s with nothing new on screen (stress
        test 2026-11-18)."""
        cut = self._cut_event()
        cut.clear()                         # before the check: a restart now still counts
        if self._superseded():
            return          # a second "Hey Jarvis" replaced this command: no box, no wait
        if getattr(self, "extras_on", False):
            self._forward_away(text)        # away mode: his Telegram chat sees it too
        box = getattr(text, "box", None)    # jarvis.chats: names for the box only, `text` is a count
        if box:
            text, full, restricted = box, True, False
        if restricted is None:
            from .agent import is_refusal
            restricted = is_refusal(text)
            if not restricted and getattr(self, "extras_on", False):
                try:
                    from . import summarize     # chats / mail / bank pages: never read
                    restricted = bool(summarize.is_refusal(text))
                except Exception:
                    restricted = False
        if restricted and hasattr(self.overlay, "restricted"):
            # Something Jarvis won't do: red "Restricted", a short shake, then gone
            # (design note).
            self.overlay.restricted(text)
            # Longer for a refusal of many words (2026-12-25: its 29 words went after 3.5 s).
            hold = max(self.RESTRICTED_S, min(45.0, len(text.split()) / 3.0)) \
                if hold is None else hold
        elif full:
            # A long answer to read (the spend list): every line, and time to read it.
            self.overlay.message(text, status=status, error=error, full=True)
            hold = max(4.0, min(45.0, len(text.split()) / 2.5)) if hold is None else hold
        else:
            self.overlay.message(text, status=status, error=error)
        words = len(text.split())
        if hold is not None:
            seconds = hold
        elif reading or error or words > 12:
            # Long text now shows in full (the box grows, design note: "If
            # there is lengthy text and the answer is not even visible, what's the
            # point?"), so it stays up long enough to read: ~3 words a second, up to 45 s
            # (8 s cut longer answers short). "Hey Jarvis" / "terminate" end it sooner.
            seconds = max(1.6, min(45.0, words / 3.0))
        else:
            # A glance ("Paused."); a sentence at the same 3 words a second (2026-12-25:
            # "couldn't start it. Press play there." went after 1.4 s).
            seconds = max(1.4, words / 3.0)
        if getattr(self, "listener", None) is None:
            time.sleep(seconds)             # typed commands: no second wake, no stop ear
        elif self.control is not None:
            self.control.let_read(cut, seconds)
        else:
            cut.wait(seconds)
        self.overlay.hide().wait(1.0)

    # ---- on / off -------------------------------------------------------

    def shutdown(self) -> None:
        """Turn Jarvis off completely. Nothing restarts it; only a manual start does."""
        if self._stopping:
            return
        self._stopping = True
        log.info("shutting down by voice")
        if self.control is not None:
            self.control.end(quiet=True)
        # Second Brain goes too (design note: "The shutdown thing is good"; nothing
        # keeps running after "shut down"). Sets its stop event and moves on.
        try:
            from . import secondbrain
            secondbrain.stop()
        except Exception:
            log.debug("second brain stop failed", exc_info=True)
        # The 2026-11-20 feature modules (timers, history, Telegram, phone...): every
        # thread stops (a design rule). A timer still pending shows at the next start.
        try:
            from . import extras
            extras.stop_all()
        except Exception:
            log.debug("feature modules stop failed", exc_info=True)
        try:
            from . import habits
            habits.stop()                         # the habit table's builder thread
        except Exception:
            log.debug("habits stop failed", exc_info=True)
        self.overlay.message("Turning off. Start me again from the desktop or the Start menu.",
                             status="Jarvis")
        time.sleep(1.8)
        self.overlay.hide().wait(1.0)
        if self.ducker is not None:
            self._duck = None
            self.ducker.restore()
            self.ducker.wait(2.0)
        replayer = getattr(self, "replayer", None)
        if replayer is not None:
            try:
                replayer.stop(wait=2.0)          # lets go of the backup brain first
            except Exception:
                log.exception("error while stopping the local replay")
        for part in (self.listener, self.brain, self.whisper):
            stop = getattr(part, "stop", None)
            if stop:
                try:
                    stop()
                except Exception:
                    log.exception("error while stopping %r", part)
        try:
            from . import games
            games.stop()
        except Exception:
            log.debug("game watcher stop failed", exc_info=True)
        self.overlay.close()
        # Background threads (mic, models) must not keep the process alive.
        threading.Timer(1.0, lambda: os._exit(0)).start()

    def _on_stop_event(self) -> None:
        """The Suite set Local\\JarvisStop: the same path as the voice command "shut down"
        (ducked volumes back, child servers and Second Brain stopped)."""
        log.info("stop requested by the Suite")
        self.shutdown()

    def run(self, typed: bool = False) -> None:
        threading.Thread(target=self._startup, args=(typed,), daemon=True,
                         name="startup").start()
        self.overlay.run()
        os._exit(0)

    def _startup(self, typed: bool) -> None:
        """Load the models while the box says so. The model server starts first
        because it takes longest; the speech models load meanwhile."""
        self.overlay.message("Starting up…", status="Jarvis")
        # memory.json couldn't be used as it was (jarvis.memory: kept aside, said here).
        notes = [self.memory.problem] if getattr(self.memory, "problem", None) else []
        # Paid calls go in data/spend.jsonl, and an API out of credit stays paused until
        # he says "resume ..." (jarvis.spend, design note). Real starts only (tests
        # never call _startup), before the brain makes its first Claude call.
        try:
            from . import spend
            spend.enable(self.cfg.get("spend"))
        except Exception:
            log.exception("spend tracking didn't start")
        realtime.configure(self.cfg.get("realtime"))
        timing.enable(self.cfg.get("timing"))        # when each part happened (numbers)
        # A reply to a question that lists choices, matched to the choice he meant
        # (jarvis.replypick, design note: "NBX YL" for "NBX-YL"): free local match,
        # then the brain's own Claude client picks from the list. Off with [followup]
        # enabled = false; the model step alone with [followup] ai_pick = false.
        try:
            from . import replypick
            fu = self.cfg.get("followup", {})
            replypick.configure(
                enabled=bool(fu.get("enabled", False)),
                ai=bool(fu.get("ai_pick", True)) and not self.dry_run,
                client=lambda: getattr(self.brain, "client", None),
                model=self.cfg.get("llm", {}).get("claude_model"))
            log.info("reply pick: %s, model step %s", "on" if replypick.ON else "off",
                     "on" if replypick.AI else "off")
        except Exception:
            log.exception("the reply pick didn't start")
        # The Guardian (sub-agent 01, jarvis.guardian, design note): "what's next"
        # reads its state and the shared ledger. Real starts only (tests never call this).
        try:
            from . import guardian
            guardian.enable(self.cfg.get("guardian"))
            log.info("guardian link: %s", "on" if guardian.enabled() else "off")
        except Exception:
            log.exception("the Guardian link didn't start")
        # His name dictionary (jarvis.vocab, design note): every hearing picks
        # from data/vocab.json + memory.names. Real starts only (tests never call this).
        try:
            from . import vocab
            vocab.enable(bool(self.cfg["stt"].get("vocab", {}).get("enabled", True)))
            log.info("vocab: %d names in the dictionary", len(vocab.entries(
                None, vocab.memory_names(self.memory))) if vocab.enabled() else 0)
        except Exception:
            log.exception("the name dictionary didn't start")
        # His default apps (jarvis.defaults, design note), kept in
        # data/settings.json. Real starts only (tests never call this).
        from . import defaults
        defaults.enable()
        log.info("default apps: %s", defaults.summary(self.cfg))
        # Second Brain (jarvis.secondbrain, design note): start / stop / feed it.
        # Real starts only, never a dry run (tests never call this).
        if not self.dry_run:
            try:
                from . import secondbrain
                secondbrain.enable(self.cfg.get("second_brain"))
            except Exception:
                log.exception("the Second Brain link didn't start")
        # The Suite's stop switch (jarvis.stopevent, 2026-12-02): the named event
        # Local\JarvisStop shuts Jarvis down the way "shut down" does. Real starts only.
        if not self.dry_run:
            try:
                from . import stopevent
                stopevent.start(self._on_stop_event)
            except Exception:
                log.exception("the stop event didn't start")
        # Rule 31 (design note): nothing of Jarvis's on the graphics card while he
        # plays. The watcher keeps games.gpu_game() current for the backup brain, the
        # local Whisper and the idle replay. Real starts only (tests never call this).
        try:
            from . import games
            games.configure(self.cfg)
            games.start()
        except Exception:
            log.exception("the game watcher didn't start")
        # Phrase training's result line ("Batch 1: ...") is shown once (jarvis.phrase_learn);
        # only on real starts, so a test can never mark the real one as shown.
        self._phrase_notes = True
        try:
            from .phrase_learn import take_summary
            summary = take_summary()
            if summary:
                notes.append(summary)
        except Exception:
            log.debug("phrase summary failed", exc_info=True)
        brain_thread = None
        if self.cfg["llm"].get("enabled", True):
            from .brain import Brain
            from .cloud_brain import make_brain

            def start_brain() -> None:
                try:
                    brain = make_brain(self.cfg["llm"], speed=self.cfg.get("speed"))
                    brain.cancel = self._cancel     # [speed]: no fresh try after a stop
                    if self.cfg["llm"].get("eyes", True) and hasattr(brain, "on_ready"):
                        # Eyes (look at a window, then click) use the same Claude client,
                        # once Claude is ready (it may finish after Jarvis is).
                        def give_eyes(b) -> None:
                            from . import eyes
                            eyes.configure(b.client, b.model, self._cancel)
                            log.info("eyes ready (%s)", b.model)
                        brain.on_ready = give_eyes
                    if hasattr(brain, "on_loading"):
                        # A command waits for the backup brain to load: say so (owner
                        # 2026-11-18 02:10: "some sort of feedback ... loading backup").
                        brain.on_loading = lambda why: self.overlay.working(
                            "Loading backup brain")
                    try:
                        brain.start()
                    except Exception:
                        if type(brain) is Brain:
                            raise
                        # Claude unreachable (no internet, no key): the local model.
                        log.exception("Claude brain didn't start; using the local model")
                        brain = Brain(self.cfg["llm"])
                        brain.start()
                    self.brain = brain
                    log.info("startup: brain is %s", getattr(brain, "model", "the local model"))
                except Exception:
                    log.exception("model server failed to start")
                    notes.append("The AI model didn't start, so only fixed commands work.")

            brain_thread = threading.Thread(target=start_brain, daemon=True)
            self._brain_starting = brain_thread
            from . import eyes
            eyes.starting = brain_thread
            brain_thread.start()

        if not typed and self.cfg["stt"].get("whisper", {}).get("enabled", True):
            from .whisper import Whisper

            def start_whisper() -> None:
                w = Whisper(self.cfg["stt"]["whisper"])
                try:
                    t = time.monotonic()
                    w.start(keep_trying=True)    # not ready yet: Parakeet meanwhile
                    self.whisper = w
                    log.info("startup: whisper on the GPU %s in %.1f s",
                             "ready" if w.ready else "not up", time.monotonic() - t)
                except Exception:
                    log.exception("whisper didn't start; using Parakeet for commands")
                    w.stop()

            threading.Thread(target=start_whisper, daemon=True).start()
        # ElevenLabs Scribe, the main hearing when it answers in time (design note
        # ~01:00). Real voice runs only: no audio leaves the PC in typed / dry runs.
        self.scribe = None
        if not typed and not self.dry_run:
            from .scribe import make_scribe       # logs "cloud hearing: ..." either way
            self.scribe = make_scribe(self.cfg["stt"])

        # Before the wait for the speech models, not after it (2026-12-25): the mic opened
        # 0.2 to 4 s later than it could.
        # Learning from confirmed commands (design note): the store and the
        # memorized lane on every real start; the media check and the idle replay only
        # when Jarvis really acts (not typed, not a dry run).
        self._start_learning()
        if not typed and not self.dry_run:
            self._media_checks = True
        self._start_habits()
        # Spotify's cold-start settings and the optional prewarm (jarvis.spotify, owner
        # 2026-11-21: "Spotify always is very laggy when it opens the first time").
        if not self.dry_run:
            try:
                from . import spotify
                spotify.startup(self.cfg)
            except Exception:
                log.exception("the Spotify settings didn't load")

        voice = None
        if not typed and not self.dry_run:
            from .duck import Ducker
            self.ducker = Ducker()
            self.ducker.recover()        # volumes a crashed run left turned down
            self.tools.ducker = self.ducker   # an app's own volume (tools._volume)
        if not typed:
            try:
                from .listener import Listener
                log.info("startup: imports done at %.1f s", time.monotonic() - _LAUNCHED)
                models, voice = (part.result() for part in self._early or _load_early(self.cfg))
                self.listener = Listener(self.cfg, self.overlay, voice, models)
                self.tools.listener = self.listener      # dictation watches the mic
                if self.cfg["general"].get("stop_on_input", True) and not self.dry_run:
                    from .inputwatch import InputWatch
                    self.inputwatch = InputWatch(self._input_should_arm, self._input_stop)
                    self.inputwatch.start()
                self.listener.on_stop = self._heard_stop  # his trained "terminate"
                if self.cfg["stt"].get("keep_audio", True) and not self.dry_run:
                    # Every command's audio + what was heard, to improve the hearing from
                    # real use (design note). jarvis.voicelog.
                    from .voicelog import VoiceLog
                    self.listener.voicelog = VoiceLog(
                        max_mb=float(self.cfg["stt"].get("keep_audio_mb", 2000)))
                    log.info("voice log: keeping each command's audio in %s",
                             self.listener.voicelog.folder)
                log.info("startup: speech models loaded at %.1f s", time.monotonic() - _LAUNCHED)
            except Exception:
                log.exception("listener failed to load")
                self._flash("I couldn't load the speech models, so I'm turning off. Start me again.",
                            error=True)
                self.shutdown()
                return
        if typed and brain_thread:
            brain_thread.join()
        # The AI model and the local Whisper may still be loading (2026-12-25): a command that
        # needs the first waits for it (_brain_up); Scribe and Parakeet hear without the second.
        log.info("startup: ready at %.1f s", time.monotonic() - _LAUNCHED)
        # The 2026-11-20 feature modules (jarvis.extras): timers, routines, history,
        # summaries, numbers, PC controls, phone, Telegram, the commands page (tests never
        # call _startup). Their threads start a few seconds after the Ready note (a timer
        # that ended while Jarvis was off shows then). A dry run decides with them too
        # (2026-12-02: "tell me all commands", timers, the clock, scroll all went to
        # Claude in the README's first try), but starts none of their threads.
        try:
            from . import extras
            from .apphooks import AppHooks
            self.hooks = AppHooks(self)
            self.extras_on = True
            if self.dry_run:
                extras.enable_all(self.cfg, self.hooks, start=False)
            else:
                threading.Timer(3.0 if not typed else 0.0,
                                lambda: extras.enable_all(self.cfg, self.hooks)).start()
        except Exception:
            log.exception("the feature modules didn't start")

        if typed:
            msg = "Ready for typed commands."
        else:
            msg = "Ready. Say \"Hey Jarvis\"."
            if self.cfg["voice"].get("enabled", True) and not (voice is not None and voice.enrolled):
                msg += " Until you set up your voice, anyone can use me."
        if typed:
            self._flash(" ".join([msg] + notes), reading=bool(notes))
            self._type_loop()
            return
        self._ready(msg, notes, brain_thread)
        if not self.dry_run:
            try:
                self._start_replay()
            except Exception:
                log.exception("the local replay didn't start")
        threading.Thread(target=self._cleanup_loop, daemon=True, name="cleanup").start()
        threading.Thread(target=self._health_loop, daemon=True, name="health").start()
        from .media import warm_up
        warm_up()
        if getattr(self.listener, "learner", None) is not None:
            threading.Thread(target=self._wake_learning_loop, daemon=True,
                             name="wake-learning").start()

    def _ready(self, msg: str, notes: list[str], brain_thread) -> None:
        """The mic opens and the box says Jarvis is ready; on the very first start the
        listener's card does (jarvis.firstrun)."""
        # Mic first, so "Hey Jarvis" works while the Ready note is still up.
        from . import firstrun
        first = not self.dry_run and firstrun.is_first(self.cfg)
        shown = len(notes)
        if first:                           # the listener shows it once the mic delivers
            self.listener.card = "\n".join([firstrun.CARD] + notes)
        self.listener.start(self)
        if not first:
            self.overlay.message(" ".join([msg] + notes), status="Jarvis")
            time.sleep(4.0 if notes else 1.6)
            # don't hide a command that has started, or a note about the mic
            if self.listener.state == "idle" and not self.listener._hide_at:
                self.overlay.hide()
        if brain_thread:
            brain_thread.join()
        why = getattr(self.brain, "start_trouble", lambda: None)()
        if why:
            notes.append(why)
        if first and notes[shown:] and self.listener.card:     # not up yet: it carries the note
            self.listener.card = "\n".join([firstrun.CARD] + notes)
        elif notes[shown:] and self.listener.state == "idle" and not self._busy.locked():
            self._flash(" ".join(notes[shown:]))

    def _cleanup_loop(self) -> None:
        """Temp-folder cleanup: checked now and then daily, only while Jarvis runs."""
        from . import cleanup
        while not self._stopping:
            try:
                res = cleanup.maybe_clean(self.cfg["cleanup"])
                if res and res.bytes >= 50 * 1024 * 1024 and self.listener.state == "idle" \
                        and not self._busy.locked():
                    self.overlay.message(f"Cleared {cleanup.human(res.bytes)} of old temp files.",
                                         status="Jarvis")
                    time.sleep(2.5)
                    if self.listener.state == "idle":
                        self.overlay.hide()
            except Exception:
                log.exception("temp cleanup failed")
            for _ in range(24 * 60):              # re-check daily
                if self._stopping:
                    return
                time.sleep(60)

    HEALTH_S = 600.0

    def _health_loop(self) -> None:
        """One line every 10 minutes (25 Dec 2026 05:33: four MemoryErrors, and nothing in
        the log said what had run out)."""
        while not self._stopping:
            time.sleep(self.HEALTH_S)
            try:
                log.info("%s", _health())
            except Exception:
                log.debug("couldn't read the memory", exc_info=True)

    def _wake_learning_loop(self) -> None:
        """Every 15 min: if enough new wake data came in, retrain the personal wake word
        in a separate low-priority process (it keeps the new model only if it's not
        worse, and the listener reloads it). Not while a game runs (a design rule)."""
        from . import games, wakelearn
        from .wakeword import MODEL_FILE
        proc = None
        while not self._stopping:
            for _ in range(15 * 60):
                if self._stopping:
                    return
                time.sleep(1)
            try:
                if proc is not None and proc.poll() is None:
                    continue
                if wakelearn.retrain_due(MODEL_FILE) and not games.is_gaming():
                    proc = wakelearn.start_retrain()
            except Exception:
                log.exception("wake retrain check failed")

    def _type_loop(self) -> None:
        print("Type a command as if you'd said it after \"Hey Jarvis\". Ctrl+C to quit.",
              flush=True)
        while not self._stopping:
            try:
                line = input("> ")
            except (EOFError, KeyboardInterrupt):
                self.overlay.close()
                return
            if self.follow_up:
                self.follow_up = None             # typed mode: the next line is the answer
            else:
                self.overlay.listening()
                time.sleep(0.4)
            self.handle(line)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="jarvis")
    ap.add_argument("--type", action="store_true", help="type commands instead of speaking")
    ap.add_argument("--dry-run", action="store_true", help="show the box but don't act")
    ap.add_argument("--no-model", action="store_true", help="fixed commands only")
    ap.add_argument("--startup", action="store_true",
                    help="started by Windows at sign-in (jarvis.autostart)")
    args = ap.parse_args(argv)
    _setup_logging()
    pkg = _app_package()
    log.info("launch: %s%s", f"inside app package {pkg}" if pkg else "normal (no app package)",
             ", at sign-in" if args.startup else "")
    try:
        cfg = load_config()
    except Exception as e:
        # Shortcut and sign-in starts have no console: say it in the box and the log.
        log.error("config.toml couldn't be read: %s", e)
        from .config import DEFAULTS
        _notice(DEFAULTS, f"config.toml has a mistake, so Jarvis didn't start: {e}. "
                          "Fix it, or copy config.example.toml again.")
        sys.exit(1)
    # A ping with the reason when Claude refuses a call. In the background: it imports the
    # Claude library, which held up the whole start by 7 to 25 s (2026-12-25).
    threading.Thread(target=refused.install, args=("Jarvis",), daemon=True).start()
    whichbrowser.setup(cfg)             # the browser this PC has (config.toml's first)
    from . import config as _config
    if _config.LOADED_FROM is not None and _config.LOADED_FROM.name == "config.example.toml":
        # No config.toml: never run on other settings without a word (his own file
        # missing for a moment would otherwise change his mic and brain silently).
        log.warning("no config.toml: using config.example.toml")
        _notice(cfg, "No config.toml, so Jarvis is using config.example.toml. Copy it to "
                     "config.toml to keep your own settings.", error=False)
    if args.startup:
        # Design note: start with Windows. Wait for the mic and network first; a
        # Jarvis he started meanwhile wins, and this one leaves without a word.
        from . import autostart
        go, facts = autostart.wait_for_sign_in(cfg, running=lambda: _is_running(JARVIS_MUTEX),
                                               signed_in=autostart.just_signed_in)
        log.info("startup at sign-in: %s %s", "starting" if go else "Jarvis already running;"
                 " leaving", facts)
        if not go:
            sys.exit(0)
    if not _single_instance():
        # The shortcut runs without a console, so a print() here was invisible.
        print("Jarvis is already running.")
        if not args.type:
            _notice(cfg, "Jarvis is already running. Say \"Hey Jarvis\".", error=False)
        sys.exit(0)
    if args.no_model:
        cfg["llm"]["enabled"] = False
    if _is_running(SETUP_MUTEX):
        _notice(cfg, "Voice setup is running. Finish it first, then start Jarvis.")
        sys.exit(0)
    global _LAUNCHED
    _LAUNCHED = time.monotonic()        # not the wait for the mic and network at sign-in
    early = None if args.type else _load_early(cfg)
    try:
        jarvis = Jarvis(cfg, dry_run=args.dry_run)
        jarvis._early = early
    except Exception:
        log.exception("Jarvis couldn't start")
        _notice(cfg, "Jarvis couldn't start. Try once more. If it fails again, the reason is in "
                     "data/jarvis.log.")
        sys.exit(1)
    jarvis.run(typed=args.type)


def _load_early(cfg: dict) -> tuple:
    """The speech models and the voice check load from the first moment of a start, side by
    side: they take longest (4 s), don't hold Python up, and "ready" waited for them alone
    (2026-12-25). (speech models, voice check), as futures; Jarvis._startup collects them."""
    def speech():
        from .speechmodels import start_models   # not the listener: its imports take longer
        return start_models(cfg["stt"])

    def voice():
        from .voiceid import VoiceID
        return VoiceID(cfg["voice"])

    pool = ThreadPoolExecutor(2, thread_name_prefix="early-load")
    parts = pool.submit(speech), pool.submit(voice)
    pool.shutdown(wait=False)
    return parts


def _notice(cfg: dict, text: str, error: bool = True) -> None:
    """Show one message in the box for a few seconds, then return."""
    ov = Overlay(cfg["overlay"])

    def show() -> None:
        ov.message(text, status="Jarvis", error=error)
        time.sleep(max(5.0, len(text.split()) / 3.0))
        ov.hide().wait(1)
        ov.close()

    threading.Thread(target=show, daemon=True).start()
    ov.run()
