"""Phone scenes through Sinric Pro: "open popcorn" turns on the projector and speaker
(design note: "there is an app on my phone called Home IR, which is voice-run by
saying 'Hey Google, open popcorn' ... give this command to Jarvis ... while my phone is
also locked"; route picked 11:3x: "Through Sinric Pro").

How it works: Home IR (a phone IR app) keeps a websocket to Sinric
Pro and fires the phone's IR blaster when its Sinric devices (Projector, Speaker,
Cinema = both) get setPowerState. Jarvis only asks Sinric Pro's REST API for that:
POST https://api.sinric.pro/api/v1/devices/{id}/action, header X-SINRIC-API-KEY, body
{"type": "request", "action": "setPowerState", "value": "{\\"state\\":\\"On\\"}"}.
Works with the phone locked; the phone must be in the room pointing at them.

- The key: ONLY the Windows user variable JARVIS_SINRIC_API_KEY. Never logged, never
  shown, never in a file, only in that header, only to api.sinric.pro over https.
- Device IDs: `[phoneir] devices = {cinema = "<id>"}` in config.toml if given, else read
  once from GET /api/v1/devices by name (NAMES below) and kept in memory.
- Sinric answers "queued": it doesn't confirm the IR reached them. Home IR's own check
  (its `confirm` setting, a PC broadcast) is off and never worked on his network.
- "Make sure" for the speaker (`speaker_check`, 2026-12-03; on by default since
  2026-12-04): the speaker is a Bluetooth output of this PC when it is on, so after the
  speaker command Jarvis watches Windows' output list (`pcaudio.speaker_present`) for
  `speaker_wait_s` (20 s: Home IR's own 15 s plus a margin). Home IR's speaker code is a
  power TOGGLE and Home IR ignores On / Off (it fires the same code for both), so:
  nothing is sent when the speaker is already in the wanted state. A toggle is pressed
  again (at most `speaker_retoggles`, 2: design note "sure, can test this" to "up
  to 2 more times") ONLY when a press cannot switch a working speaker the wrong way:
  Windows positively knows the device (`speaker_known` True), every look of the whole
  wait was a clear "not there yet" (no "can't tell", no call or dictation holding the
  audio), and at least `speaker_boot_s` passed since the phone fired the last press;
  a last look comes right before. Otherwise it says "Could not confirm ..." and why.
  `speaker_retoggles = 0` = the 4 Dec behaviour (never twice). Discrete codes keep
  `speaker_tries`. A `speaker_device` name Windows doesn't know at all
  (`pcaudio.speaker_known`, any state) says so and sends nothing to the speaker. The
  projector is never pressed again by this check.
- The check runs in the background (2026-12-25, his log: scenes took 3.1 s median, 39.2 s
  worst, all in the check; a new "Hey Jarvis" cancelled them and he repeated 5 times in a
  minute). The command ends once the presses are sent. One check at a time. A newer
  speaker order ends it (no more presses); one asking for the same state while it still
  runs sends nothing to the speaker (a second toggle would switch it back): the running
  check presses again if needed. "terminate" and shut-down stop it; a second "Hey Jarvis"
  alone doesn't. Success is silent; a failure is said in the box.
  An order while an earlier press is still on its way (the list not there yet, inside
  `speaker_boot_s`) presses nothing at once: its check waits for that press, then presses
  once if the speaker isn't as he last asked.
- Off until enable() (app startup) and until the key is set.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time

log = logging.getLogger("jarvis.phoneir")

ACTIONS = frozenset({"phone_scene"})
KEY_VAR = "JARVIS_SINRIC_API_KEY"
API = "https://api.sinric.pro/api/v1"

# scene -> the Sinric device names that can mean it (lower case), first wins
NAMES = {
    "popcorn": ("cinema", "popcorn", "projector + speaker", "projector and speaker", "both"),
    "projector": ("projector",),
    "speaker": ("speaker", "jukebox"),
}
SAID = {"popcorn": "the projector and speaker", "projector": "the projector",
        "speaker": "the speaker"}

DEFAULTS = {
    "enabled": True,
    "timeout_s": 8.0,
    "devices": {},          # scene -> Sinric device id (optional; else found by name)
    # "Popcorn" (projector + speaker) as two commands, projector first, then the speaker
    # a moment later (2026-11-24, his log: on 21, 22, 23 Nov "Open Popcorn" said success,
    # then 20-40 s later he turned the speaker on by itself every time: the phone's
    # combined device reached the projector but missed the speaker).
    "popcorn_split": True,
    "split_gap_s": 1.5,
    # Make sure the speaker switched (2026-12-03, owner: "'popcorn' is also supposed to
    # open the speakers, but it doesn't because the speakers' IR blaster thing is weak.
    # So I have to say it again."). On since 2026-12-04 (owner: "sure, can test this");
    # [phoneir] speaker_check = false = exactly the old behaviour.
    "speaker_check": True,
    "speaker_device": "Sound Slick",   # part of its Windows output name
    # From the phone firing the code until the speaker must be listed (power on +
    # Bluetooth reconnect). Home IR's own check waited 15 s for on, 10 s for off: 15 s
    # plus a 5 s margin (2026-12-04 check: 12 s was shorter than a slow reconnect).
    "speaker_wait_s": 20.0,
    # Sends in all, ONLY for a "discrete" code. A toggle code is never sent a second
    # time on a timeout: a send that did arrive late would switch it back. It says
    # "could not confirm" instead (2026-12-04 check).
    "speaker_tries": 3,
    # Home IR holds the speaker code until 4 s after the projector's last press (its 3
    # presses take ~2 s): in popcorn the speaker fires ~4.5 s after Jarvis sends it.
    "phone_hold_s": 4.5,
    # Home IR's speaker code (Ir.SPEAKER_POWER, NEC 0x01) toggles. "discrete" only if a
    # real "on" code is ever added there: resends may then come sooner.
    "speaker_code": "toggle",
    # Toggle code only: more presses after the first, each only when Windows knows the
    # speaker, saw it clearly absent (on) / still there (off) for the whole wait, and
    # `speaker_boot_s` passed since the phone fired the last press (design note:
    # "up to 2 more times"; audit M2). 0 = never press a toggle twice.
    "speaker_retoggles": 2,
    # The speaker's own power-on plus Bluetooth reconnect, counted from when the phone
    # fires the code: no second toggle before this, whatever speaker_wait_s says.
    "speaker_boot_s": 15.0,
    "speaker_poll_s": 0.5,
}

NOT_SET = ("Sinric Pro isn't linked yet. Make an API key and save it as "
           "JARVIS_SINRIC_API_KEY (steps in docs/PHONE_SETUP.md).")

OFFLINE = ("The IR app on your phone isn't connected to Sinric Pro, so nothing would happen. "
           "Open it, fill in the Sinric Pro App Key, App Secret and device IDs, and "
           "tap \"Save and connect\".")

_cfg: dict = dict(DEFAULTS)
_on = False
_ids: dict[str, str] = {}
_ids_lock = threading.Lock()
_hooks = None


def enable(cfg: dict | None = None, hooks=None) -> None:
    global _cfg, _on, _hooks, _job
    stop()
    _job = None
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _hooks = hooks
    _ids.clear()


def disable() -> None:
    global _cfg, _on, _hooks, _job
    stop()
    _job = None
    _cfg, _on, _hooks = dict(DEFAULTS), False, None
    _ids.clear()


def enabled() -> bool:
    return _on


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|please|just|jarvis|okay|ok|go|hey) )*"
_END = r"(?: (?:please|now|for me|on my phone|from my phone|using my phone))*"
_ON = r"(?:turn on|switch on|start|power on)"
_OFF = r"(?:turn off|switch off|stop|power off|shut off|shut down)"
_PS = r"(?:the )?projector and (?:the )?speakers?"
_FORMS = [
    # His three names (design note: "Cinema should only be the projector.
    # Popcorn should be both. Jukebox should be just a speaker."):
    # popcorn = projector + speaker
    (rf"(?:open|start|run|turn on|switch on) popcorn|popcorn (?:mode|time)(?: on)?",
     "popcorn", "On"),
    (rf"{_ON} {_PS}|{_PS} on", "popcorn", "On"),
    (rf"(?:close|stop|end|turn off|switch off) popcorn|popcorn (?:mode )?off",
     "popcorn", "Off"),
    # cinema = the projector only (2026-11-23 "Turn on cinema." was dropped, 2026-11-25
    # 11:49 "Open Cinema." looked for a file)
    (rf"(?:open|start|run|turn on|switch on) cinema|cinema (?:mode|time)(?: on)?|"
     rf"cinema on", "projector", "On"),
    (rf"(?:close|stop|end|turn off|switch off) cinema|cinema (?:mode )?off",
     "projector", "Off"),
    (rf"{_OFF} {_PS}|{_PS} off", "popcorn", "Off"),
    # one device
    (rf"{_ON} (?:the )?projector|(?:the )?projector on", "projector", "On"),
    (rf"{_OFF} (?:the )?projector|(?:the )?projector off", "projector", "Off"),
    (rf"{_ON} (?:the )?(?:speakers?|jukebox)|(?:the )?speakers? on|open jukebox",
     "speaker", "On"),
    (rf"{_OFF} (?:the )?(?:speakers?|jukebox)|(?:the )?speakers? off|close jukebox",
     "speaker", "Off"),
]
_RX = [(re.compile(rf"^{_POL}(?:{p}){_END}$"), scene, state) for p, scene, state in _FORMS]


def _norm(text: str) -> str:
    from .commands import normalize
    return normalize(text or "")


def _match_one(t: str) -> tuple[str, dict] | None:
    for rx, scene, state in _RX:
        if rx.match(t):
            return "phone_scene", {"scene": scene, "state": state}
    return None


_SCENE_WORDS = r"\bpop ?corn\b|\bcinema\b|\bprojector\b|\bspeakers?\b|\bjukebox\b"


def _first_sentence(text: str) -> str:
    """The first sentence of a hearing ("Open popcorn. So I don't click there.")."""
    return re.split(r"(?<=[.!?])\s+", (text or "").strip(), maxsplit=1)[0]


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    from .turn import one_sided
    if not _on or one_sided(text, alt):     # "close popcorn" / "... when this ends"
        return None
    t = _norm(text)
    if not t:
        return None
    got = _match_one(t)
    if got is None:
        # "Open popcorn. So I don't click there." (2026-11-25 11:49): the request is the
        # first sentence and the rest is talk. Only when the second hearing asks for
        # the very same thing (or there is none).
        first = _norm(_first_sentence(text))
        one = _match_one(first) if first and first != t else None
        if one is not None:
            if one_sided(first, text):         # "Close popcorn. No, don't."
                return None
            if not (alt and alt.strip()):
                return one
            a = _norm(alt)
            if _match_one(a) == one or _match_one(_norm(_first_sentence(alt))) == one:
                return one
        return None
    # The second hearing must not be a different sentence (rule 27: a TV line that
    # happens to say "popcorn time").
    if got and alt and alt.strip():
        a = _norm(alt)
        if a and _match_one(a) is None and not re.search(_SCENE_WORDS, a):
            return None
    return got


def asks(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    return match(text, alt)


# ---- Sinric Pro --------------------------------------------------------------------------

def _read_var(name: str) -> str:
    v = os.environ.get(name, "")
    if v:
        return v.strip()
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "").strip()
    except Exception:
        return ""


def _request(method: str, path: str, key: str, body: dict | None, timeout: float):
    """(status, json or None). The key only in the header, the host fixed."""
    import requests
    headers = {"X-SINRIC-API-KEY": key, "Content-Type": "application/json"}
    r = requests.request(method, API + path, headers=headers,
                         data=json.dumps(body) if body is not None else None,
                         timeout=timeout)
    try:
        data = r.json()
    except Exception:
        data = None
    return int(r.status_code or 0), data


def _call(method: str, path: str, key: str, body: dict | None = None):
    from .tools import ToolError
    try:
        return _request(method, path, key, body, float(_cfg.get("timeout_s", 8.0)))
    except Exception as e:
        # Never the key or the response text in the log.
        log.info("sinric %s %s: no answer (%s)", method, path.split("/")[1], type(e).__name__)
        raise ToolError("I couldn't reach Sinric Pro. Is the PC online?")


def _device_id(scene: str, key: str) -> str:
    from .tools import ToolError
    given = (_cfg.get("devices") or {}).get(scene)
    if given:
        return str(given)
    with _ids_lock:
        if scene in _ids:
            return _ids[scene]
        status, data = _call("GET", "/devices", key)
        if status in (401, 403):
            raise ToolError("Sinric Pro refused the API key. Check JARVIS_SINRIC_API_KEY.")
        devices = (data or {}).get("devices") if isinstance(data, dict) else None
        if not isinstance(devices, list):
            log.info("sinric: no device list, HTTP %s", status)
            raise ToolError("Sinric Pro didn't list your devices.")
        by_name = {}
        for d in devices:
            if isinstance(d, dict):
                did = d.get("id") or d.get("_id") or d.get("deviceId")
                name = str(d.get("name") or "").strip().lower()
                if did and name:
                    by_name.setdefault(name, str(did))
        for sc, names in NAMES.items():
            for n in names:
                if n in by_name:
                    _ids.setdefault(sc, by_name[n])
                    break
        log.info("sinric: %d devices, scenes found: %s", len(devices), sorted(_ids))
        if scene not in _ids:
            want = " or ".join(f'"{n}"' for n in NAMES[scene][:2])
            raise ToolError(f"I can't find a Sinric Pro device called {want}. Add its ID "
                            f"under [phoneir] devices in config.toml.")
        return _ids[scene]


def run_scene(scene: str, state: str = "On") -> str:
    from .tools import ToolError
    key = _read_var(KEY_VAR)
    if not key:
        raise ToolError(NOT_SET)
    state = "Off" if str(state).lower() == "off" else "On"
    did = _device_id(scene, key)
    if not re.fullmatch(r"[A-Za-z0-9_\-]{6,64}", did):
        raise ToolError("That Sinric Pro device ID doesn't look right.")
    # Sinric queues a command for an offline device and still says success (owner
    # 2026-11-21 11:38: "I don't think it gave the command to my phone"; Home IR had been
    # offline since 11 Nov). Check the phone is listening first.
    status, data = _call("GET", f"/devices/{did}", key)
    dev = (data or {}).get("device") if isinstance(data, dict) else None
    if isinstance(dev, dict) and dev.get("isOnline") is False:
        log.info("sinric %s: device offline", scene)
        raise ToolError(OFFLINE)
    body = {"type": "request", "action": "setPowerState",
            "value": json.dumps({"state": state})}
    status, data = _call("POST", f"/devices/{did}/action", key, body)
    ok = isinstance(data, dict) and data.get("success") is True
    log.info("sinric %s %s: HTTP %s, success=%s", scene, state, status, ok)
    if status in (401, 403):
        raise ToolError("Sinric Pro refused the API key. Check JARVIS_SINRIC_API_KEY.")
    if not ok:
        raise ToolError("Sinric Pro didn't take it.")      # the HTTP number is in the log
    word = "on" if state == "On" else "off"
    return f"Told your phone to turn {SAID[scene]} {word}."


# ---- making sure the speaker switched ------------------------------------------------

class World:
    """Everything the speaker check touches outside this module (tests replace WORLD)."""

    def present(self, name: str) -> bool | None:
        """Is the speaker in Windows' active output list? None = can't tell."""
        from .pcaudio import speaker_present
        return speaker_present(name)

    def report(self, name: str) -> str:
        """The matching devices and their Windows states, for the log."""
        from .pcaudio import speaker_report
        return speaker_report(name)

    def known(self, name: str) -> bool | None:
        """Does Windows know a device by that name at all, in any state? None = can't
        tell."""
        from .pcaudio import speaker_known
        return speaker_known(name)

    def audio_busy(self) -> str | None:
        """A call or dictation app holding the audio (the Bluetooth device may be on its
        hands-free side then, so the list would mislead), else None."""
        pcs = getattr(getattr(getattr(_hooks, "app", None), "listener", None),
                      "pc_sound", None)
        for fn in ("mic_taken", "call_app"):
            try:
                got = getattr(pcs, fn)() if hasattr(pcs, fn) else None
            except Exception:
                got = None
            if got:
                return str(got)
        return None

    def cancelled(self, job) -> bool:
        """"terminate" (or his click) stopped a command. restart_for_wake (a second "Hey
        Jarvis") sets the same flag, after raising app._gen, and it can stay set long
        after: a flag that came with a new generation is the wake's until it clears."""
        try:
            if _hooks is None:
                return False
            flag = _hooks.cancelled()          # before the generation: it is raised first
            gen = getattr(getattr(_hooks, "app", None), "_gen", None)
            if not flag:
                job.gen, job.not_stop = gen, False
            elif gen != job.gen:
                job.gen, job.not_stop = gen, True
            return bool(flag) and not job.not_stop
        except Exception:
            return False

    def heard_stop(self, job) -> bool:
        """"terminate" with no command running to carry it. While Jarvis is idle the
        listener hears it only through idle_stop (one slot: a switch-off countdown keeps
        it); "Hey Jarvis, terminate" only shows in the words it is hearing."""
        lis = getattr(getattr(_hooks, "app", None), "listener", None)
        if lis is None:
            return False
        if getattr(lis, "idle_stop", None) is None:
            lis.idle_stop = job.terminate
        said = getattr(lis, "_partial", "") or ""
        if said == job.words:
            return False
        job.words = said
        from .commands import stop_in_request
        return stop_in_request(said, getattr(lis, "stop_word", "terminate"))

    def done(self, job) -> None:
        lis = getattr(getattr(_hooks, "app", None), "listener", None)
        if lis is not None and getattr(lis, "idle_stop", None) == job.terminate:
            lis.idle_stop = None

    def spawn(self, fn) -> None:
        threading.Thread(target=fn, daemon=True, name="jarvis-speaker-check").start()

    def box_taken(self) -> bool:
        """Is a command in progress (its box is on screen)?"""
        return bool(_hooks is not None and _hooks.busy())

    def tell(self, text: str) -> None:
        if _hooks is not None:
            _hooks.show(text, status="Phone", error=True)

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def now(self) -> float:
        return time.monotonic()


WORLD = World()


class _Check:
    """One background look at the speaker after a press."""

    def __init__(self, want: bool, hold_s: float):
        self.want, self.hold_s = want, max(0.0, hold_s)
        self.fired_at = WORLD.now() + self.hold_s    # when the phone fires that press
        self.words = ""            # the listener's words at the last look
        self.over = False          # a newer order or shut-down: nothing more
        self.stopped = False       # "terminate"
        self.done = False
        self.press = want          # where the last press sent takes the speaker
        self.held = False          # no press of its own yet: an earlier one is on its way
        app = getattr(_hooks, "app", None)
        gen, cmd = getattr(app, "_gen", None), getattr(app, "_cmd_gen", None)
        # a command already replaced by a second "Hey Jarvis" keeps its older generation
        self.gen = min(cmd, gen) if isinstance(cmd, int) and isinstance(gen, int) else gen
        # outside a command, a flag already up is left over, not a stop for this check
        self.not_stop = cmd is None and bool(app is not None and _hooks.cancelled())

    def terminate(self) -> None:
        self.stopped = True


_job: _Check | None = None            # the latest check
_press_lock = threading.Lock()        # a resend and a newer order never cross
_run_lock = threading.Lock()          # never two checks at once


def _new_order(want: bool | None) -> bool:
    """He gave an order that reaches the speaker (want None: sent without a check). True:
    a check for this very state is still running, so leave the speaker to it. Else any
    earlier check presses nothing more."""
    with _press_lock:
        job = _job
        if job is None:
            return False
        if job.want == want and not (job.done or job.over or job.stopped):
            return True
        job.over = True
        return False


def _gone(job: _Check) -> bool:
    """No more looks or presses for this check."""
    if not (job.over or job.stopped):
        try:
            if WORLD.heard_stop(job) or WORLD.cancelled(job):
                job.stopped = True
        except Exception:
            log.debug("speaker check: stop word unreadable", exc_info=True)
    return job.over or job.stopped


def _coming(before: bool | None) -> _Check | None:
    """The check whose press is still on its way (Windows' list `before` isn't there yet,
    inside the speaker's boot time): another toggle now could undo it."""
    job = _job
    if job is None or before is None or before == job.press or \
            str(_cfg.get("speaker_code", "toggle")).lower() == "discrete":
        return None
    boot = float(_cfg.get("speaker_boot_s", 15.0))
    return job if WORLD.now() < job.fired_at + boot else None


def _start_check(want: bool, hold_s: float = 0.0, after: _Check | None = None) -> None:
    """after: no press was sent for this order; `after`'s is still on its way."""
    global _job
    job = _Check(want, hold_s)
    if after is not None:
        job.press, job.fired_at, job.held = after.press, after.fired_at, True
    lis = getattr(getattr(_hooks, "app", None), "listener", None)
    job.words = getattr(lis, "_partial", "") or ""
    with _press_lock:
        stop()
        _job = job
    WORLD.spawn(lambda: _run_check(job))


def _run_check(job: _Check) -> str:
    """The background check; the box only hears about a failure or a "terminate"."""
    with _run_lock:                    # an older one leaves within one poll
        try:
            said = "" if job.over else _make_sure(job)
        except Exception:
            log.exception("speaker check failed")
            said = "Checking the speaker failed."
        finally:
            job.done = True
            try:
                WORLD.done(job)
            except Exception:
                log.debug("speaker check: couldn't let go", exc_info=True)
    if said and said not in (ON_TEXT, OFF_TEXT):
        while WORLD.box_taken() and not job.over:     # never a stale line over a newer order
            WORLD.sleep(0.3)
        if not job.over:
            WORLD.tell(said)
    return said


def stop() -> None:
    """Shut-down (or a newer check): the running check presses nothing more."""
    if _job is not None:
        _job.over = True


ON_TEXT = "Speaker is on."
OFF_TEXT = "Speaker is off."
STOPPED = "Stopped checking the speaker."
SWITCHING = "The speaker is still switching; I'll press it once more if it needs it."


def _checking() -> bool:
    return bool(_cfg.get("speaker_check", False))


def _device() -> str:
    return str(_cfg.get("speaker_device") or "")


def _not_found() -> str | None:
    """The sentence for a speaker_device name Windows doesn't know at all (renamed, or
    paired with the phone instead), else None. Nothing is sent to the speaker then: off
    and missing look the same in the active list, so "already off" would be a guess."""
    try:
        known = WORLD.known(_device())
    except Exception:
        log.debug("speaker name check failed", exc_info=True)
        return None
    if known is False:
        log.info("speaker check: no output device named %r", _device())
        return (f'I can\'t find a sound device named "{_device()}" in Windows, so I sent '
                f'nothing to the speaker. Check [phoneir] speaker_device.')
    return None


def _report() -> str:
    try:
        return WORLD.report(_device())
    except Exception:
        return "unreadable"


def _speaker_now() -> bool | None:
    """The speaker's state as far as Windows can tell, or None (behave as before)."""
    w = WORLD
    try:
        if w.audio_busy():
            return None
        return w.present(_device())
    except Exception:
        log.debug("speaker check failed", exc_info=True)
        return None


def _watch(job: _Check, seconds: float, want: bool | None = None) -> bool | None:
    """Wait up to `seconds` for the speaker to reach job.want. True = it did, False = it
    didn't, None = can't tell any more (list unreadable, a call started) or the check is
    over (_gone)."""
    w = WORLD
    step = max(0.05, float(_cfg.get("speaker_poll_s", 0.5)))
    end = w.now() + max(0.0, seconds)
    while True:
        if _gone(job):
            return None
        now = _speaker_now()
        if now is None:
            return None
        if now == (job.want if want is None else want):
            return True
        if w.now() >= end:
            return False
        w.sleep(min(step, max(0.0, end - w.now())) or step)


def _known_for_sure() -> bool:
    """Windows positively knows the speaker device (any state). None / False / an error
    = no: a second toggle needs this proof."""
    try:
        return WORLD.known(_device()) is True
    except Exception:
        log.debug("speaker name check failed", exc_info=True)
        return False


def _make_sure(job: _Check) -> str:
    """After the first speaker command: watch, send again while it didn't switch.
    Returns how it ended ("" = can't tell, or a newer order took over).

    A toggle code is pressed again only when that press cannot switch a working
    speaker the wrong way (see the module notes): Windows knows the device, every look
    of the wait was a clear "not switched", and `speaker_boot_s` passed since the phone
    fired the last press. Never the projector."""
    from .tools import ToolError
    w = WORLD
    want, hold_s = job.want, job.hold_s
    state = "On" if want else "Off"
    word = "on" if want else "off"
    toggle = str(_cfg.get("speaker_code", "toggle")).lower() != "discrete"
    if toggle:
        tries = 1 + max(0, int(_cfg.get("speaker_retoggles", 2)))
    else:
        tries = max(1, int(_cfg.get("speaker_tries", 3)))
    wait = max(0.0, float(_cfg.get("speaker_wait_s", 20.0)))
    boot = max(0.0, float(_cfg.get("speaker_boot_s", 15.0))) if toggle else 0.0
    sent = 1
    if job.held:
        # Let the earlier press land (or be clearly missed), then look, then press once.
        _watch(job, max(0.0, job.fired_at + max(wait, boot) - w.now()), want=job.press)
        while not _gone(job) and w.now() < job.fired_at + boot:
            w.sleep(max(0.05, min(0.5, job.fired_at + boot - w.now())))
        now = None if _gone(job) else _speaker_now()
        if now is None:
            return STOPPED if job.stopped else ""
        if now == want:
            return ON_TEXT if want else OFF_TEXT
        with _press_lock:
            if _gone(job):
                return STOPPED if job.stopped else ""
            try:
                run_scene("speaker", state)
            except ToolError as e:
                return f"Sending to the speaker again failed: {e}"
            job.press, job.fired_at, hold_s = want, w.now(), 0.0
    # When the phone fired the last press (Home IR holds the first one in popcorn).
    fired_at = job.fired_at
    while True:
        # Watch the full wait, and never less than the speaker's boot time.
        until = max(w.now() + (wait + hold_s if sent == 1 else wait),
                    fired_at + boot)
        got = _watch(job, max(0.0, until - w.now()))
        if got is True:
            log.info("speaker %s after %d send(s)", word, sent)
            return ON_TEXT if want else OFF_TEXT
        if got is None:
            if _gone(job):
                log.info("speaker check stopped after %d send(s) (%s)", sent,
                         "terminate" if job.stopped else "newer order or shut-down")
                return STOPPED if job.stopped else ""
            log.info("speaker check: can't tell any more after %d send(s)", sent)
            return ""
        if sent >= tries:
            log.info("speaker didn't go %s after %d sends", word, sent)
            if toggle and sent == 1:
                return (f"Could not confirm the speaker came {word}." if want
                        else "Could not confirm the speaker went off.")
            if toggle:
                return (f"Speaker did not show as {word} after {sent} presses. If it is "
                        f"{word} anyway, it may be linked to another device; if not, the "
                        f"phone's signal may not be reaching it.")
            if want:
                return (f"Speaker did not come on after {sent} tries. The phone's "
                        f"signal may not be reaching it.")
            return (f"Speaker did not go off after {sent} tries. The phone's signal "
                    f"may not be reaching it.")
        if toggle and not _known_for_sure():
            log.info("speaker check: Windows can't confirm it knows %r: toggle not resent",
                     _device())
            return (f"Could not confirm the speaker came {word}. Windows can't tell me "
                    f"whether it knows the speaker, so I didn't press its power again."
                    if want else
                    f"Could not confirm the speaker went off. Windows can't tell me "
                    f"whether it knows the speaker, so I didn't press its power again.")
        # One more look right before a resend: a toggle must never undo a slow switch.
        last = _speaker_now()
        if last is None:
            return STOPPED if _gone(job) and job.stopped else ""
        if last == want:
            return ON_TEXT if want else OFF_TEXT
        if w.now() < fired_at + boot:        # never sooner than the boot time
            continue
        with _press_lock:
            if _gone(job):
                return STOPPED if job.stopped else ""
            sent += 1
            log.info("speaker %s: press %d of %d (%s code)", word, sent, tries,
                     "toggle" if toggle else "discrete")
            try:
                run_scene("speaker", state)
            except ToolError as e:
                return f"Sending to the speaker again failed: {e}"
        fired_at = job.fired_at = w.now()


def _speaker_alone(state: str) -> str:
    """Jukebox (the speaker on its own) with the check on."""
    want = state == "On"
    pending = _new_order(want)
    missing = _not_found()
    if missing:
        return missing
    before = _speaker_now()
    old = _coming(before)
    if pending and (old or before != want):
        log.info("speaker %s already being checked: nothing sent", state.lower())
        return (f"I already told your phone to turn the speaker {state.lower()}; I'm "
                f"still checking it.")
    if old:
        _start_check(want, after=old)
        return SWITCHING
    if before is not None and before == want:
        # Already there: the code toggles, so sending would switch it back.
        log.info("speaker already %s: nothing sent (Windows: %s)", "on" if want else "off",
                 _report())
        return "Speaker is already on." if want else "Speaker is already off."
    out = run_scene("speaker", state)
    if before is not None:              # can't tell: exactly as before, no check
        _start_check(want)
    return out


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    args = args or {}
    scene = str(args.get("scene") or "").strip().lower()
    state = "Off" if str(args.get("state") or "On").lower() == "off" else "On"
    if scene not in NAMES:
        raise ToolError("I don't know that phone scene.")
    label = f"Phone  ·  {SAID[scene]} {'on' if state == 'On' else 'off'}"

    def run():
        if scene == "popcorn" and _cfg.get("popcorn_split", True):
            said = run_popcorn(state)
        elif scene == "speaker" and _checking():
            said = _speaker_alone(state)
        else:
            if scene != "projector":
                _new_order(None)        # sent unchecked: an older check stays out of it
            said = run_scene(scene, state)
        from . import whenends
        note = whenends.switched_off(scene) if state == "Off" else whenends.switched_on(scene)
        return f"{said}{note}" if note else said
    return Plan(label, run)


def run_popcorn(state: str = "On", sleep=None) -> str:
    """The projector, then the speaker, as two commands (DEFAULTS["popcorn_split"])."""
    from .tools import ToolError
    word = "on" if str(state).lower() != "off" else "off"
    want = word == "on"
    pending = _new_order(want)          # before anything: no old resend after this order
    # Read before anything is sent: a speaker already on must not get the toggle.
    before = _speaker_now() if _checking() else None
    missing = _not_found() if _checking() else None
    first = run_scene("projector", state)           # offline / no key: raises, as before
    if missing:
        return f"{first} {missing}"
    (sleep or time.sleep)(float(_cfg.get("split_gap_s", 1.5)))
    old = _coming(before)
    if pending and (old or before != want):
        log.info("popcorn: speaker %s already being checked, nothing sent to it", word)
        return (f"{first} I had already told the speaker to turn {word}; I'm still "
                f"checking it.")
    if old:
        _start_check(want, after=old)
        return f"{first} {SWITCHING}"
    if before is not None and before == want:
        log.info("popcorn: speaker already %s, nothing sent to it (Windows: %s)", word,
                 _report())
        return f"{first} The speaker was already {word}, so I left it alone."
    try:
        run_scene("speaker", state)
    except ToolError as e:
        return f"{first} The speaker didn't take it: {e}"
    if before is not None:
        _start_check(want, hold_s=float(_cfg.get("phone_hold_s", 4.5)))
    return f"Told your phone to turn the projector and speaker {word}."


COMMANDS = [
    {"bucket": "phone", "action": "phone_scene",
     "say": ["open popcorn", "close popcorn", "turn on the projector and speaker",
             "open cinema", "projector on", "open jukebox", "turn off the speaker"],
     "does": "Your phone turns the projector and / or speaker on or off by IR (an IR app on it, "
             "through Sinric Pro), even while it's locked.",
     "notes": ["needs the Sinric Pro API key (docs/PHONE_SETUP.md)",
               "the phone must be in the room, its IR end pointing at them",
               "works from Telegram too"]},
]
