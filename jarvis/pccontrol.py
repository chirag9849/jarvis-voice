"""PC controls (owner item 12, 2026-11-20): screen brightness and input, Bluetooth
headphones, lock the PC, clipboard history, screenshots, file search.

Actions (`ACTIONS`), each a fixed phrase (`match`) and a plan (`plan`):

- brightness {screen, level | step}: DDC/CI over Windows' dxva2 monitor API, by HIS
  screen numbers (`control.monitors()`: 1 = right 144 Hz, 2 = middle 240 Hz main,
  3 = left projector). Mapping: `control.monitors()` lists every HMONITOR (from
  EnumDisplayMonitors) with his number; for each one we ask dxva2
  GetPhysicalMonitorsFromHMONITOR for ITS physical monitors, so a DDC handle always
  belongs to the screen we numbered. monitorcontrol's own `get_monitors()` list order is
  never used. A screen that doesn't answer DDC/CI (the projector, or DDC/CI off in the
  monitor's menu): "Screen 3 doesn't let me change its brightness." Refresh rate and
  resolution are never touched (his numbers depend on refresh rates).
- monitor_input {screen, input}: VCP 0x60, only inputs the monitor's capabilities list.
- primary_monitor {screen}: make one of his screens Windows' primary (main) display
  (design note), through `displays.set_primary` (the same change as Settings >
  "Make this my main display", no clicking), checked afterwards. His screen numbers and
  "main screen" in the brightness phrases (`main_screen`) stay as they are.
- headphones {op: connect | disconnect, name}: paired Bluetooth audio, the ToothTray
  recipe (Core Audio: endpoint -> IDeviceTopology -> connector -> the KS filter it is
  connected to ("{2}.\\\\?\\bth..."), IKsControl on that filter, KSPROPERTY_ONESHOT_RECONNECT
  / _DISCONNECT, a GET with no data). After a connect: waits for the endpoint to come
  up, then makes it the sound output (the same pycaw call as tools._audio_output).
- lock_pc: LockWorkStation. Never unlocks. Sleep / shut down / restart stay blocked.
- clipboard_back {n}: Windows clipboard history (WinRT through clipboard_history.ps1)
  item n (0 = newest) back on the clipboard. He presses Ctrl+V himself. Anything that
  looks like a password / code / key (`looks_secret`) is never shown or logged.
- screenshot {target}: a screen by his number, "this window", or all screens, saved as
  PNG in his Pictures\\Screenshots (known folder, may be on OneDrive), never AppData.
- find_file {query} / {open: n} / {latest, kind} (the newest file in Downloads): Everything's es.exe (voidtools), top results in the box;
  "open the first one" opens it through open_place (media / documents only).

Tiers (rule 6, owner to confirm): all free. Brightness and input are like volume
(ordinary, reversible, asked for), and so is the primary display; lock only protects. Off until `enable()`.
"""
from __future__ import annotations

import ctypes
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from . import timing, winfocus
from .commands import _WORDNUM
from .defaults import _squash
from .files import NUMBER_WORD, NUMBERS

log = logging.getLogger("jarvis.pccontrol")

ACTIONS = frozenset({"brightness", "monitor_input", "primary_monitor", "headphones", "lock_pc", "clipboard_back",
                     "screenshot", "find_file"})

DEFAULTS = {
    "brightness_step": 15,        # "brighter" / "darker"
    "dim_step": 30,               # "dim the middle screen"
    "connect_wait_s": 8.0,        # headphones: how long to wait for the endpoint
    "everything": "",             # full path of es.exe if it isn't in the usual places
    "find_results": 5,
    "found_keep_s": 180,          # "open the first one" works this long after a search
    "screenshot_dir": "",         # empty = his Pictures\Screenshots
    "main_screen": 2,             # his "main screen" (2 = middle 240 Hz main);
                                  # Windows' primary is the projector on this PC (probe)
}

HERE = Path(__file__).resolve().parent
CLIP_PS1 = HERE / "clipboard_history.ps1"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_cfg: dict = dict(DEFAULTS)
_on = False
_lock = threading.Lock()

# Exits to the world. enable(**fakes) replaces any of them (tests fake every one).
_x: dict = {}


def enable(cfg: dict | None = None, **fakes) -> None:
    """Turn the module on (the app calls it at startup). `fakes` replace exits:
    monitors, front_hwnd, ddc, bt, set_primary, set_output, clip, lock, capture, window_rect,
    pictures, write, now, clock, sleep, run, es_path, open_path, monitor_of, downloads."""
    global _cfg, _on
    _cfg = dict(DEFAULTS)
    _cfg.update(cfg or {})
    _x.clear()
    _x.update(fakes)
    _found.clear()
    _pending.clear()
    _CAPS.clear()
    _on = True


def disable() -> None:
    global _on
    _on = False
    _x.clear()
    _found.clear()
    _pending.clear()


def enabled() -> bool:
    return _on


def _get(name: str):
    f = _x.get(name)
    return f if f is not None else _REAL[name]()


# ---- secrets: never shown, never logged ------------------------------------------------

_SECRET_RX = [re.compile(p) for p in (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}",
    r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{10,}",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}", r"\bgithub_pat_[A-Za-z0-9_]{20,}",
    r"\bAKIA[0-9A-Z]{16}\b", r"\bAIza[0-9A-Za-z_-]{30,}", r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.",                      # JWT
    r"\b\d{5,12}:[A-Za-z0-9_-]{30,}\b",                                  # bot tokens
    r"(?i)\b(?:password|passwd|pwd|passcode|pin|otp|one[- ]time (?:password|code)|"
    r"verification code|security code|auth(?:entication)? code|secret|api[ _-]?key|"
    r"access[ _-]?key|token|cvv|upi pin)\b\s*(?:is\b|:|=|-)",
    r"(?i)\b(?:otp|code|pin|password|passcode)\b\D{0,25}\b\d{4,8}\b",
    r"(?i)[?&](?:token|key|api_key|apikey|access_token|password|pwd|sig|signature|secret|"
    r"code|auth)=[^&\s]{6,}",
    r"\b(?:\d[ -]?){13,19}\b",                                           # card numbers
)]
_URL = re.compile(r"(?i)^(?:https?://|www\.)\S+$|^[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$")


def _entropy(s: str) -> float:
    n = len(s)
    if not n:
        return 0.0
    counts: dict = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _classes(s: str) -> int:
    return sum(bool(re.search(p, s)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))


def _token_secret(tok: str) -> bool:
    tok = tok.strip("'\"()[]{}<>,;")
    if len(tok) < 8 or _URL.match(tok) or re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", tok):
        return False
    if re.fullmatch(r"[0-9a-fA-F]{32,}", tok):
        return True
    if len(tok) >= 20 and _classes(tok) >= 2 and _entropy(tok) >= 3.5:
        return True
    return False


def looks_secret(text: str | None) -> bool:
    """A password, OTP, PIN, API key, token or card number? Then it's never shown, logged
    or sent anywhere. Errs on the side of yes."""
    if not text:
        return False
    t = text.strip()
    if re.fullmatch(r"\d{4,8}", t):                                  # OTP / PIN alone
        return True
    if any(rx.search(t) for rx in _SECRET_RX):
        return True
    words = t.split()
    if len(words) == 1:
        w = words[0]
        if _URL.match(w):
            return False
        if 8 <= len(w) <= 128 and _classes(w) >= 3:                  # password-like
            return True
        return _token_secret(w)
    for w in words:
        w = w.strip("'\"()[]{}<>,;.:")
        if len(w) >= 20 and _token_secret(w):
            return True
        # A password inside a sentence: lower, upper and digits mixed in one word.
        if (8 <= len(w) <= 64 and not _URL.match(w) and re.search(r"[a-z]", w)
                and re.search(r"[A-Z]", w) and re.search(r"\d", w)
                and (re.search(r"[^A-Za-z0-9]", w) or len(w) >= 10)):
            return True
    return False


def preview(text: str, limit: int = 80) -> str:
    """Up to `limit` characters, whole words, never "..." (a design rule)."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if len(t) <= limit:
        return t
    cut = t[:limit + 1].rsplit(" ", 1)[0] if " " in t[:limit + 1] else t[:limit]
    return cut.rstrip(" ,;:-")


# ---- screens ---------------------------------------------------------------------------

_NUM = {"1": 1, "one": 1, "first": 1, "1st": 1, "won": 1, "2": 2, "two": 2, "second": 2,
        "2nd": 2, "to": 2, "too": 2, "3": 3, "three": 3, "third": 3, "3rd": 3,
        "4": 4, "four": 4, "fourth": 4, "4th": 4}
_SCR = r"(?:screen|monitor|display)"
_SCREEN = (rf"(?:(?:the |my |this )?{_SCR} (?:number |no )?(?P<n1>1|2|3|4|one|two|three|four)"
           rf"|(?:the |my )?(?P<n2>first|second|third|fourth|1st|2nd|3rd|4th) {_SCR}"
           rf"|(?:the |my )?(?P<side>left|middle|center|centre|right|main|primary)(?: side)? {_SCR}"
           rf"|(?:the |my )?(?P<proj>projector)(?: {_SCR})?"
           rf"|(?P<all>(?:all|both|every)(?: of)?(?: the| my)? {_SCR}s?|all (?:the |my )?{_SCR}s)"
           rf"|(?P<this>(?:this|the current|current|my) {_SCR}|the {_SCR})"
           rf"|{_SCR}s?)")


def _screen_spec(m: re.Match | None) -> str:
    if m is None:
        return "front"
    g = m.groupdict()
    if g.get("n1") or g.get("n2"):
        return str(_NUM[g.get("n1") or g.get("n2")])
    if g.get("side"):
        return {"center": "middle", "centre": "middle", "primary": "main"}.get(g["side"], g["side"])
    if g.get("proj"):
        return "projector"
    if g.get("all"):
        return "all"
    return "front"


def _monitors() -> list[dict]:
    return _get("monitors")()


def resolve_screens(spec: str, mons: list[dict]) -> list[dict] | str:
    """The screens a spec names, or a message when there's no such screen."""
    if not mons:
        return "I can't see any screens."
    if spec == "all":
        return list(mons)
    if spec.isdigit():
        n = int(spec)
        hit = [m for m in mons if m.get("number") == n]
        if hit:
            return hit
        from .control import no_screen
        return no_screen(n, mons)
    if spec == "main":
        hit = [m for m in mons if m.get("number") == int(_cfg.get("main_screen") or 0)]
        hit = hit or [m for m in mons if m.get("primary")]
        return hit or [mons[0]]
    if spec == "projector":
        hit = [m for m in mons if "projector" in (m.get("name") or "")]
        return hit or "I don't see a projector screen."
    if spec in ("left", "middle", "right"):
        hit = [m for m in mons if re.search(rf"\b{spec}\b", m.get("name") or "")]
        return hit or f"There's no {spec} screen."
    # "front": the screen the window in front is on.
    try:
        num = _get("monitor_of")(_get("front_hwnd")(), mons)
    except Exception:
        num = None
    hit = [m for m in mons if m.get("number") == num]
    return hit or [next((m for m in mons if m.get("primary")), mons[0])]


def _names(nums: list[int]) -> str:
    nums = sorted(nums)
    if len(nums) == 1:
        return f"screen {nums[0]}"
    return "screens " + ", ".join(map(str, nums[:-1])) + f" and {nums[-1]}"


# ---- the primary display ----------------------------------------------------------------

def set_primary_screen(spec: str) -> str:
    mons = _monitors()
    hit = resolve_screens(spec, mons)
    if isinstance(hit, str):
        return hit
    if len(hit) != 1:
        return "Say one screen to make your main display."
    from . import stage
    stage.forget()
    n, new = hit[0]["number"], hit[0]["device"]
    if hit[0].get("primary"):
        return f"Screen {n} is already your main display."
    old = _main_device(mons)
    if not _make_primary(hit[0]):
        return f"Windows didn't make screen {n} your main display."
    if old:
        stage.note("primary_monitor", "main display", lambda: _main_device(_monitors()) == new,
                   lambda: _primary_back(old))
    return f"Screen {n} is now your main display."


def _main_device(mons: list[dict]) -> str | None:
    return next((m["device"] for m in mons if m.get("primary")), None)


def _make_primary(mon: dict) -> bool:
    n = mon["number"]
    result = _get("set_primary")(mon["device"])
    if result in ("done", "already"):
        for _ in range(60):                  # Windows takes a moment to rearrange
            if _main_device(_monitors()) == mon["device"]:
                timing.saw(True)
                from . import livestate      # every screen's place is counted from the main one
                livestate.WORLD._mons = None
                return True
            _get("sleep")(0.05)
    timing.saw(False)
    log.warning("primary display: screen %s not switched (%s)", n, result)
    return False


def _primary_back(device: str) -> str:
    """ "Undo" (jarvis.stage): the screen that was the main display before."""
    mon = next((m for m in _monitors() if m["device"] == device), None)
    if mon is None:
        return "The screen that was your main display isn't connected any more."
    if not _make_primary(mon):
        return f"Windows didn't make screen {mon['number']} your main display again."
    return f"Screen {mon['number']} is your main display again."


# ---- DDC/CI (dxva2), with explicit argtypes ---------------------------------------------

class _PhysicalMonitor(ctypes.Structure):
    _fields_ = [("handle", wintypes.HANDLE), ("description", wintypes.WCHAR * 128)]


class Ddc:
    """Windows' monitor configuration API. Only the calls Jarvis needs."""
    LUMINANCE = 0x10
    INPUT = 0x60

    def __init__(self):
        d = ctypes.WinDLL("dxva2", use_last_error=True)
        d.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HMONITOR,
                                                              ctypes.POINTER(wintypes.DWORD)]
        d.GetPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HMONITOR, wintypes.DWORD,
                                                      ctypes.POINTER(_PhysicalMonitor)]
        d.DestroyPhysicalMonitor.argtypes = [wintypes.HANDLE]
        d.GetVCPFeatureAndVCPFeatureReply.argtypes = [
            wintypes.HANDLE, wintypes.BYTE, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD)]
        d.SetVCPFeature.argtypes = [wintypes.HANDLE, wintypes.BYTE, wintypes.DWORD]
        d.GetCapabilitiesStringLength.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        d.CapabilitiesRequestAndCapabilitiesReply.argtypes = [wintypes.HANDLE, ctypes.c_char_p,
                                                              wintypes.DWORD]
        for f in ("GetNumberOfPhysicalMonitorsFromHMONITOR", "GetPhysicalMonitorsFromHMONITOR",
                  "DestroyPhysicalMonitor", "GetVCPFeatureAndVCPFeatureReply", "SetVCPFeature",
                  "GetCapabilitiesStringLength", "CapabilitiesRequestAndCapabilitiesReply"):
            getattr(d, f).restype = wintypes.BOOL
        self.d = d

    def physical(self, hmon: int) -> list[tuple[int, str]]:
        n = wintypes.DWORD()
        if not self.d.GetNumberOfPhysicalMonitorsFromHMONITOR(wintypes.HMONITOR(hmon),
                                                              ctypes.byref(n)) or not n.value:
            return []
        arr = (_PhysicalMonitor * n.value)()
        if not self.d.GetPhysicalMonitorsFromHMONITOR(wintypes.HMONITOR(hmon), n.value, arr):
            return []
        return [(int(p.handle or 0), p.description) for p in arr]

    def get(self, h: int, code: int) -> tuple[int, int]:
        cur, mx = wintypes.DWORD(), wintypes.DWORD()
        if not self.d.GetVCPFeatureAndVCPFeatureReply(wintypes.HANDLE(h), code, None,
                                                      ctypes.byref(cur), ctypes.byref(mx)):
            raise OSError("no DDC/CI answer")
        return int(cur.value), int(mx.value)

    def set(self, h: int, code: int, value: int) -> None:
        if not self.d.SetVCPFeature(wintypes.HANDLE(h), code, int(value)):
            raise OSError("DDC/CI refused")

    def caps(self, h: int) -> str:
        n = wintypes.DWORD()
        if not self.d.GetCapabilitiesStringLength(wintypes.HANDLE(h), ctypes.byref(n)) or not n.value:
            raise OSError("no DDC/CI capabilities")
        buf = ctypes.create_string_buffer(n.value)
        if not self.d.CapabilitiesRequestAndCapabilitiesReply(wintypes.HANDLE(h), buf, n.value):
            raise OSError("no DDC/CI capabilities")
        return buf.value.decode("ascii", "replace")

    def close(self, h: int) -> None:
        try:
            self.d.DestroyPhysicalMonitor(wintypes.HANDLE(h))
        except Exception:
            pass


def _with_physical(mon: dict, job):
    """Run job(ddc, [handles]) on the screen's own physical monitors, closing them after.
    Returns job's result, or None when the screen has no DDC/CI handle."""
    ddc = _get("ddc")
    handles = [h for h, _ in ddc.physical(mon["handle"]) if h]
    if not handles:
        return None
    try:
        return job(ddc, handles)
    finally:
        for h in handles:
            ddc.close(h)


def _retry(fn, tries: int = 2):
    for i in range(tries):
        try:
            return fn()
        except OSError:
            if i == tries - 1:
                raise
            _get("sleep")(0.05)


def _reads(ddc, h: int, code: int, want: int) -> bool:
    """Does the screen itself say so now? It drops an order without a word."""
    def ok() -> bool:
        try:
            got = ddc.get(h, code)[0]
            return got & 0xFF == want if code == Ddc.INPUT else abs(got - want) <= 2      # some round it
        except OSError:
            return False                         # busy, or already on another input
    return winfocus.seen(ok, 1.0, _get("sleep"))


def set_brightness(spec: str, level: int | None = None, step: int | None = None) -> str:
    mons = _monitors()
    picked = resolve_screens(spec, mons)
    if isinstance(picked, str):
        return picked
    done: dict[int, list[int]] = {}
    refused, stayed = [], []
    for mon in picked:
        def job(ddc, handles):
            out = None
            for h in handles:
                cur, mx = _retry(lambda: ddc.get(h, Ddc.LUMINANCE))
                mx = mx or 100
                pct = round(cur * 100 / mx)
                want = level if level is not None else pct + (step or 0)
                want = max(0, min(100, int(want)))
                to = round(want * mx / 100)
                _retry(lambda: ddc.set(h, Ddc.LUMINANCE, to))
                out = want if _reads(ddc, h, Ddc.LUMINANCE, to) else f"stayed at {pct}"
            return out
        try:
            got = _with_physical(mon, job)
        except Exception as e:
            log.info("brightness: screen %s: %s", mon.get("number"), e)
            got = None
        if got is None:
            refused.append(mon["number"])
        elif isinstance(got, str):
            stayed.append(f"Screen {mon['number']} took the order, but its brightness {got}%.")
        else:
            done.setdefault(got, []).append(mon["number"])
    parts = [f"{_names(nums).capitalize()} brightness {pct}%." for pct, nums in sorted(done.items())]
    for n in refused:
        parts.append(f"Screen {n} doesn't let me change its brightness.")
    return " ".join(parts + stayed)


# Input codes (MCCS VCP 0x60).
INPUT_NAMES = {0x01: "VGA 1", 0x02: "VGA 2", 0x03: "DVI 1", 0x04: "DVI 2", 0x0F: "DisplayPort 1",
               0x10: "DisplayPort 2", 0x11: "HDMI 1", 0x12: "HDMI 2", 0x1B: "USB-C"}
_INPUT_KIND = {"hdmi": (0x11, 0x12), "displayport": (0x0F, 0x10), "dvi": (0x03, 0x04),
               "vga": (0x01, 0x02), "usbc": (0x1B,)}


def input_codes(said: str) -> tuple[int, ...]:
    s = re.sub(r"[\s-]+", "", said.lower())
    s = s.replace("displayport", "displayport").replace("display port", "displayport")
    s = re.sub(r"^dp", "displayport", s)
    s = s.replace("typec", "usbc").replace("usbtypec", "usbc")
    m = re.fullmatch(r"(hdmi|displayport|dvi|vga|usbc)(1|2|one|two)?", s)
    if not m:
        return ()
    codes = _INPUT_KIND[m.group(1)]
    if m.group(2):
        i = {"1": 0, "one": 0, "2": 1, "two": 1}[m.group(2)]
        return codes[i:i + 1]
    return codes


def _caps_inputs(caps: str) -> list[int]:
    try:
        from monitorcontrol.monitorcontrol import _parse_capabilities
        got = _parse_capabilities(caps).get("inputs") or []
        return [int(x) for x in got]
    except Exception:
        m = re.search(r"\b60\(([0-9A-Fa-f ]+)\)", caps)
        return [int(x, 16) for x in m.group(1).split()] if m else []


_CAPS: dict = {}      # (hmonitor, description) -> inputs; a capabilities read takes 2-3 s


def _inputs_of(ddc, mon: dict, h: int) -> list[int]:
    key = (mon.get("handle"), tuple(mon.get("rect") or ()))
    if key not in _CAPS:
        _CAPS[key] = _caps_inputs(_retry(lambda: ddc.caps(h)))
    return _CAPS[key]


def set_input(spec: str, said: str):
    from . import tools
    mons = _monitors()
    picked = resolve_screens(spec, mons)
    if isinstance(picked, str):
        return picked
    if len(picked) != 1:
        return "Say which screen: 1, 2 or 3."
    mon = picked[0]
    n = mon["number"]
    wanted = input_codes(said)
    if not wanted:
        raise tools.ToolError(f"I don't know the input \"{said}\". Say HDMI, DisplayPort, DVI or USB-C.")

    def job(ddc, handles):
        h = handles[0]
        have = _inputs_of(ddc, mon, h)
        names = ", ".join(INPUT_NAMES.get(c, f"input {c}") for c in have) or "none it reports"
        ok = [c for c in wanted if c in have]
        if not ok:
            return f"Screen {n} doesn't report that input. It has: {names}."
        if len(ok) > 1:
            _ask_back("monitor_input", {INPUT_NAMES[c]: {"screen": str(n), "input": INPUT_NAMES[c]}
                                        for c in ok})
            return tools.Question(f"Screen {n}: " + " or ".join(INPUT_NAMES[c] for c in ok) + "?")
        try:
            cur = _retry(lambda: ddc.get(h, Ddc.INPUT))[0] & 0xFF
        except OSError:
            cur = None
        if cur == ok[0]:
            return f"Screen {n} is already on {INPUT_NAMES[ok[0]]}."
        _retry(lambda: ddc.set(h, Ddc.INPUT, ok[0]))
        name = INPUT_NAMES[ok[0]]                # on another input many screens stop answering this PC
        return f"Screen {n} is on {name} now." if _reads(ddc, h, Ddc.INPUT, ok[0]) else \
            f"I told screen {n} to switch to {name}. It doesn't say whether it did."
    try:
        out = _with_physical(mon, job)
    except Exception as e:
        log.info("input: screen %s: %s", n, e)
        out = None
    return out if out is not None else f"Screen {n} doesn't let me switch its input."


# ---- Bluetooth headphones (ToothTray's Core Audio recipe) --------------------------------

KSPROPSETID_BTAUDIO = "{7FA06C40-B8F6-4C7E-8556-E8C33A12E54D}"
KSPROPERTY_ONESHOT_RECONNECT = 0
KSPROPERTY_ONESHOT_DISCONNECT = 1
KSPROPERTY_TYPE_GET = 0x1
_PK_IFACE_NAME = "{026E516E-B814-414B-83CD-856D6FEF4822} 2"     # DEVPKEY_DeviceInterface_FriendlyName


class _Bt:
    """Paired Bluetooth audio devices through Core Audio (comtypes). devices() reads
    only; send() asks the driver to connect / disconnect (async: success only means
    the request went in)."""

    def __init__(self):
        import comtypes
        from comtypes import COMMETHOD, GUID, IUnknown
        from ctypes import HRESULT, POINTER, c_void_p
        from ctypes.wintypes import BOOL, UINT, ULONG

        class IConnector(IUnknown):
            _iid_ = GUID("{9C2C4058-23F5-41DE-877A-DF3AF236A09E}")
            _methods_ = [
                COMMETHOD([], HRESULT, "GetType", (["out"], POINTER(ctypes.c_int), "pType")),
                COMMETHOD([], HRESULT, "GetDataFlow", (["out"], POINTER(ctypes.c_int), "pFlow")),
                COMMETHOD([], HRESULT, "ConnectTo", (["in"], c_void_p, "pConnectTo")),
                COMMETHOD([], HRESULT, "Disconnect"),
                COMMETHOD([], HRESULT, "IsConnected", (["out"], POINTER(BOOL), "pbConnected")),
                COMMETHOD([], HRESULT, "GetConnectedTo", (["out"], POINTER(c_void_p), "ppConTo")),
                COMMETHOD([], HRESULT, "GetConnectorIdConnectedTo",
                          (["out"], POINTER(c_void_p), "ppwstrConnectorId")),
                COMMETHOD([], HRESULT, "GetDeviceIdConnectedTo",
                          (["out"], POINTER(c_void_p), "ppwstrDeviceId")),
            ]

        class IDeviceTopology(IUnknown):
            _iid_ = GUID("{2A07407E-6497-4A18-9787-32F79BD0D98F}")
            _methods_ = [
                COMMETHOD([], HRESULT, "GetConnectorCount", (["out"], POINTER(UINT), "pCount")),
                COMMETHOD([], HRESULT, "GetConnector", (["in"], UINT, "nIndex"),
                          (["out"], POINTER(POINTER(IConnector)), "ppConnector")),
                COMMETHOD([], HRESULT, "GetSubunitCount", (["out"], POINTER(UINT), "pCount")),
                COMMETHOD([], HRESULT, "GetSubunit", (["in"], UINT, "nIndex"),
                          (["out"], POINTER(c_void_p), "ppSubunit")),
                COMMETHOD([], HRESULT, "GetPartById", (["in"], UINT, "nId"),
                          (["out"], POINTER(c_void_p), "ppPart")),
                COMMETHOD([], HRESULT, "GetDeviceId", (["out"], POINTER(c_void_p), "ppwstrDeviceId")),
                COMMETHOD([], HRESULT, "GetSignalPath", (["in"], c_void_p, "pIPartFrom"),
                          (["in"], c_void_p, "pIPartTo"), (["in"], BOOL, "bRejectMixedPaths"),
                          (["out"], POINTER(c_void_p), "ppParts")),
            ]

        ks_args = [(["in"], c_void_p, "p"), (["in"], ULONG, "plen"), (["in"], c_void_p, "data"),
                   (["in"], ULONG, "dlen"), (["in"], POINTER(ULONG), "returned")]

        class IKsControl(IUnknown):
            _iid_ = GUID("{28F54685-06FD-11D2-B27A-00A0C9223196}")
            _methods_ = [COMMETHOD([], HRESULT, "KsProperty", *ks_args),
                         COMMETHOD([], HRESULT, "KsMethod", *ks_args),
                         COMMETHOD([], HRESULT, "KsEvent", *ks_args)]

        class KSPROPERTY(ctypes.Structure):
            _fields_ = [("Set", GUID), ("Id", ULONG), ("Flags", ULONG)]

        self.comtypes = comtypes
        self.GUID = GUID
        self.IDeviceTopology, self.IKsControl, self.KSPROPERTY = IDeviceTopology, IKsControl, KSPROPERTY

    @staticmethod
    def _com_init() -> None:
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0x2)   # apartment; harmless if already set
        except Exception:
            pass

    def _enumerator(self):
        from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
        from pycaw.constants import CLSID_MMDeviceEnumerator
        return self.comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator,
                                              self.comtypes.CLSCTX_INPROC_SERVER)

    @staticmethod
    def _wstr(p) -> str:
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(p))

    def _filters(self, dev) -> list[str]:
        out = []
        topo = dev.Activate(self.IDeviceTopology._iid_, self.comtypes.CLSCTX_ALL, None)
        topo = topo.QueryInterface(self.IDeviceTopology)
        for i in range(topo.GetConnectorCount()):
            try:
                fid = self._wstr(topo.GetConnector(i).GetDeviceIdConnectedTo())
            except Exception:
                continue
            if fid.lower().startswith("{2}.\\\\?\\bth"):
                out.append(fid)
        return out

    def devices(self) -> list[dict]:
        """[{key, name, connected, filters, render: [(endpoint id, name, active)]}]"""
        self._com_init()
        from pycaw.pycaw import AudioUtilities
        render = {d.id for d in AudioUtilities.GetAllDevices(data_flow=0, device_state=0x9)}
        groups: dict[str, dict] = {}
        for d in AudioUtilities.GetAllDevices(data_flow=2, device_state=0x9):  # active|unplugged
            try:
                filters = self._filters(d._dev)
            except Exception:
                continue
            if not filters:
                continue
            ep_name = d.FriendlyName or ""
            name = d.properties.get(_PK_IFACE_NAME)
            if not isinstance(name, str) or not name:
                m = re.search(r"\((.+)\)\s*$", ep_name)
                name = m.group(1) if m else ep_name
            # One device has a stereo (A2DP, "bthenum") and a hands-free ("bthhfenum")
            # filter; only the stereo id carries the address, so group by the name.
            name = re.sub(r"(?i)\s+hands-?free$", "", name).strip()
            key = re.sub(r"[^a-z0-9]", "", name.lower())
            g = groups.setdefault(key, {"key": key, "name": name, "connected": False,
                                        "filters": [], "render": []})
            for f in filters:
                if f not in g["filters"]:
                    g["filters"].append(f)
            active = d.state == 1 or getattr(d.state, "value", None) == 1
            if d.id in render:
                g["render"].append((d.id, ep_name, active))
                g["connected"] |= active
        return list(groups.values())

    def send(self, filter_id: str, prop: int) -> bool:
        self._com_init()
        enum = self._enumerator()
        fdev = enum.GetDevice(filter_id)
        ks = fdev.Activate(self.IKsControl._iid_, self.comtypes.CLSCTX_ALL, None)
        ks = ks.QueryInterface(self.IKsControl)
        p = self.KSPROPERTY(self.GUID(KSPROPSETID_BTAUDIO), prop, KSPROPERTY_TYPE_GET)
        got = wintypes.ULONG(0)
        try:
            ks.KsProperty(ctypes.addressof(p), ctypes.sizeof(p), None, 0, ctypes.byref(got))
            return True
        except Exception as e:
            log.info("headphones: the driver refused (%s)", type(e).__name__)
            return False


def _set_output(dev_id: str) -> None:
    """The same call tools._audio_output makes."""
    from pycaw.pycaw import AudioUtilities
    from pycaw.constants import ERole
    AudioUtilities.SetDefaultDevice(dev_id, roles=[ERole.eConsole, ERole.eMultimedia,
                                                   ERole.eCommunications])
    from .tools import default_outputs
    if not winfocus.seen(lambda: default_outputs((1,)).get(1) in (None, dev_id)):     # None: not readable
        raise OSError("the sound stayed where it was")


def _which(op: str, devs: list[dict]):
    from . import tools
    _ask_back("headphones", {d["name"]: {"op": op, "name": d["name"]} for d in devs})
    return tools.Question("Which one: " + ", ".join(d["name"] for d in devs) + "?")


def _pick_device(devs: list[dict], name: str, op: str = "connect"):
    if not devs:
        return "I don't see any paired Bluetooth headphones."
    want = re.sub(r"\b(?:my|the|bluetooth|headphones?|earphones?|earbuds|ear buds|buds|headset|"
                  r"neckband)\b", " ", name.lower())
    want = re.sub(r"\s+", " ", want).strip()
    if not want and "airpods" in name.lower():
        want = "airpods"
    if not want:
        # "my headphones": not the speakers; to disconnect, the connected ones.
        pool = [d for d in devs if not re.search(r"(?i)\bspeaker\b", d["name"])] or devs
        if op == "disconnect":
            pool = [d for d in pool if d["connected"]] or pool
        return pool[0] if len(pool) == 1 else _which(op, pool)
    hits = [d for d in devs if _squash(want) in _squash(d["name"])
            or all(w in d["name"].lower() for w in want.split())]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        import difflib
        names = {d["name"].lower(): d for d in devs}
        close = difflib.get_close_matches(want, list(names), n=1, cutoff=0.5)
        if close:
            return names[close[0]]
        return _which(op, devs)
    return _which(op, hits)


def _best_render(dev: dict):
    act = [r for r in dev["render"] if r[2]]
    if not act:
        return None
    # Stereo (A2DP) over hands-free.
    act.sort(key=lambda r: 1 if re.search(r"(?i)hands-?free|headset", r[1]) else 0)
    return act[0]


def headphones(op: str, name: str = ""):
    bt = _get("bt")
    devs = bt.devices()
    dev = _pick_device(devs, name, op)
    if not isinstance(dev, dict):
        return dev
    label = dev["name"]
    if op == "disconnect":
        if not dev["connected"]:
            return f"{label} isn't connected."
        ok = any([bt.send(f, KSPROPERTY_ONESHOT_DISCONNECT) for f in dev["filters"]])
        if not ok:
            return f"Windows didn't let me disconnect {label}."
        gone = winfocus.seen(lambda: not any(d["connected"] for d in bt.devices() if d["key"] == dev["key"]),
                             4.0, _get("sleep"), 0.25)
        return f"Disconnected {label}." if gone else f"I asked Windows to disconnect {label}, but it's still connected."
    if not dev["connected"]:
        for f in dev["filters"]:
            bt.send(f, KSPROPERTY_ONESHOT_RECONNECT)
        clock, sleep = _get("clock"), _get("sleep")
        end = clock() + float(_cfg.get("connect_wait_s", 8.0))
        while True:
            fresh = next((d for d in bt.devices() if d["key"] == dev["key"]), None)
            if fresh and fresh["connected"]:
                dev = fresh
                break
            if clock() >= end:
                from . import tools
                return tools.Failed(f"Couldn't connect {label}. Is it on and near the PC?",
                                    tried=[f"Bluetooth reconnect request to {label}"],
                                    reason="no_device")
            sleep(0.5)
        first = f"Connected {label}."
    else:
        first = f"{label} is already connected."
    out = _best_render(dev)
    if out is None:
        return first
    try:
        _get("set_output")(out[0])
    except Exception as e:
        log.info("headphones: output switch failed (%s)", type(e).__name__)
        return first + " I couldn't switch the sound to it."
    return first + " Sound is on it now."


# ---- lock -------------------------------------------------------------------------------

def is_locked() -> bool:
    """Is the PC locked, or on its sign-in screen?"""
    u = ctypes.WinDLL("user32", use_last_error=True)       # our own handle: its types are nobody else's
    u.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    u.OpenInputDesktop.restype = wintypes.HANDLE
    u.CloseDesktop.argtypes = [wintypes.HANDLE]
    desk = u.OpenInputDesktop(0, False, 1)
    if not desk:
        return True                          # the sign-in screen, or Windows' own question
    u.CloseDesktop(desk)
    try:                                     # WTSSessionInfoEx: 0 = locked, also behind the clock picture
        w = ctypes.WinDLL("wtsapi32")
        w.WTSQuerySessionInformationW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                  ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
        w.WTSFreeMemory.argtypes, w.WTSFreeMemory.restype = [ctypes.c_void_p], None
        p, n = ctypes.c_void_p(), wintypes.DWORD()
        if not w.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(p), ctypes.byref(n)):
            return False
        try:
            return n.value >= 20 and ctypes.c_long.from_address(p.value + 16).value == 0
        finally:
            w.WTSFreeMemory(p)
    except Exception as e:
        log.debug("is it locked? (%s)", type(e).__name__)
        return False


def _lock_real() -> bool:
    return bool(ctypes.windll.user32.LockWorkStation()) and winfocus.seen(is_locked, 2.0)


def lock_pc() -> str:
    if not _get("lock")():
        return "Windows didn't lock."
    return "Locked."


# ---- clipboard history -----------------------------------------------------------------

def _clip_real(op: str, n: int = 0) -> dict:
    """Run the PowerShell helper once. Contents only pass through memory."""
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                            "Bypass", "-File", str(CLIP_PS1), op, str(int(n))],
                           capture_output=True, timeout=10, creationflags=NO_WINDOW)
        line = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        return json.loads(line[-1]) if line else {"ok": False, "status": "Error"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "status": "Timeout"}
    except Exception as e:
        return {"ok": False, "status": "Error", "error": type(e).__name__}


HISTORY_OFF = ("Clipboard history is off. Press Win+V and choose Turn on, then copy "
               "things again.")


def clipboard_back(n: int = 1) -> str:
    import base64
    from . import tools
    clip = _get("clip")
    n = max(1, int(n))
    got = clip("get", n)
    status = got.get("status", "")
    if got.get("enabled") is False or status == "ClipboardHistoryDisabled":
        return HISTORY_OFF
    if status == "AccessDenied":
        return "Windows didn't let me read the clipboard history."
    if status == "NoItem":
        c = int(got.get("count") or 0)
        return tools.Failed(f"Your clipboard history only has {c} item{'s' if c != 1 else ''}.",
                            reason="not_found")
    if not got.get("ok"):
        return "I couldn't read the clipboard history."
    kind = got.get("kind")
    text = ""
    if kind == "text":
        try:
            text = base64.b64decode(got.get("text64") or "").decode("utf-8", "replace")
        except Exception:
            text = ""
    put = clip("set", n)
    if not put.get("ok"):
        return "Windows didn't let me put it back on the clipboard."
    which = "the item before that" if n == 1 else f"item {n + 1} in your clipboard history"
    tail = " Press Ctrl+V to paste it."
    if kind == "picture":
        return f"Copied back a picture.{tail}"
    if kind == "files":
        return f"Copied back some files.{tail}"
    if kind != "text" or not text.strip():
        return f"Copied back {which}.{tail}"
    if looks_secret(text):
        return f"Copied back {which}. I won't show it: it looks like a password or code."
    return f"Copied back: '{preview(text)}'.{tail}"


# ---- screenshots -----------------------------------------------------------------------

def _pictures_real() -> Path:
    """His Pictures folder (may be on OneDrive), from Windows' known folders."""
    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                    ("d", ctypes.c_ubyte * 8)]
    fid = GUID(0x33E28130, 0x4E1E, 0x4676, (ctypes.c_ubyte * 8)(0x83, 0x5A, 0x98, 0x39, 0x5C,
                                                               0x3B, 0xC3, 0xBB))
    p = ctypes.c_wchar_p()
    shell = ctypes.windll.shell32
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                           ctypes.POINTER(ctypes.c_wchar_p)]
    if shell.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(p)) != 0:
        return Path(os.path.expanduser("~")) / "Pictures"
    try:
        return Path(p.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(p)


def screenshot_dir() -> Path:
    if _cfg.get("screenshot_dir"):
        return Path(_cfg["screenshot_dir"])
    pics = Path(_get("pictures")())
    if "\\appdata\\" in str(pics).lower() + "\\":
        # The Claude app package redirects AppData writes (JARVIS_RULES mistakes): never there.
        pics = Path(os.path.expanduser("~")) / "Pictures"
    return pics / "Screenshots"


def _write_real(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _capture_real(rect):
    from . import eyes
    eyes._per_monitor_dpi()
    return eyes.capture(rect)


def _png(img) -> bytes:
    from .eyes import png_bytes
    return png_bytes(img)


def screenshot(target: str = "front") -> str:
    now = _get("now")()
    stamp = now.strftime("%Y-%m-%d %H-%M-%S")
    if target == "window":
        hwnd = _get("front_hwnd")()
        if not hwnd:
            return "There's no window in front."
        rect = _get("window_rect")(hwnd)
        # Only its part on a screen: a minimised window sits at -32000 and gave an empty picture.
        rs = [m["rect"] for m in _monitors()]
        if rs:
            rect = (max(rect[0], min(r[0] for r in rs)), max(rect[1], min(r[1] for r in rs)),
                    min(rect[2], max(r[2] for r in rs)), min(rect[3], max(r[3] for r in rs)))
        what = "window"
    else:
        mons = _monitors()
        picked = resolve_screens(target, mons)
        if isinstance(picked, str):
            return picked
        if len(picked) == 1:
            rect = tuple(picked[0]["rect"])
            what = f"screen {picked[0]['number']}"
        else:
            rs = [m["rect"] for m in picked]
            rect = (min(r[0] for r in rs), min(r[1] for r in rs),
                    max(r[2] for r in rs), max(r[3] for r in rs))
            what = "all screens"
    if rect[2] <= rect[0] or rect[3] <= rect[1]:
        return "That window isn't on a screen (it may be minimized), so there's nothing to capture."
    img = _get("capture")(rect)
    folder = screenshot_dir()
    path = folder / f"Jarvis {stamp} {what}.png"
    i = 2
    while path.exists():
        path = folder / f"Jarvis {stamp} {what} ({i}).png"
        i += 1
    _get("write")(path, _png(img))
    return f"Saved a screenshot of {what} in {folder}: {path.name}"


# ---- file search (Everything) ----------------------------------------------------------

_found: dict = {}
NO_EVERYTHING = ("File search needs Everything (voidtools). Install it from voidtools.com, "
                 "then ask again.")
_ES_CACHE: dict = {}


def _es_path_real() -> str | None:
    now = time.monotonic()
    if _ES_CACHE and now - _ES_CACHE["at"] < 60:
        return _ES_CACHE["path"]
    found = None
    cands = [_cfg.get("everything") or ""]
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        cands.append(os.path.join(root, "Everything", "es.exe"))
        cands.append(os.path.join(root, "Everything 1.5a", "es.exe"))
    cands.append(shutil.which("es.exe") or shutil.which("es") or "")
    for c in cands:
        if c and os.path.isfile(c) and os.path.basename(c).lower() == "es.exe":
            found = c
            break
    _ES_CACHE.update(at=now, path=found)
    return found


def _run_real(args: list[str], timeout: float = 8.0) -> tuple[int, bytes]:
    r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    return r.returncode, r.stdout or b""


_EXT_WORDS = {"pdf": "pdf", "pdfs": "pdf", "word": "docx;doc", "doc": "docx;doc",
              "docx": "docx;doc", "excel": "xlsx;xls;csv", "spreadsheet": "xlsx;xls;csv",
              "sheet": "xlsx;xls;csv", "xlsx": "xlsx;xls", "csv": "csv",
              "powerpoint": "pptx;ppt", "ppt": "pptx;ppt", "pptx": "pptx;ppt", "deck": "pptx;ppt",
              "slides": "pptx;ppt", "presentation": "pptx;ppt", "txt": "txt", "epub": "epub",
              "video": "mp4;mkv;avi;mov;webm;m4v", "movie": "mp4;mkv;avi;mov;webm;m4v",
              "song": "mp3;flac;m4a;wav", "mp3": "mp3", "mp4": "mp4", "mkv": "mkv",
              "photo": "jpg;jpeg;png;heic", "picture": "jpg;jpeg;png;heic",
              "image": "jpg;jpeg;png;heic", "screenshot": "png;jpg"}
_UNFINISHED = {".crdownload", ".part", ".partial", ".opdownload"}
_FILLER = {"the", "my", "a", "an", "file", "files", "document", "doc", "called", "named",
           "titled", "of", "for", "on", "in", "from", "pc", "computer", "is", "that"}
_SKIP_PATH = re.compile(r"(?i)\\(?:appdata|\$recycle\.bin|windows|program files(?: \(x86\))?|"
                        r"programdata|node_modules|\.git|system volume information)\\")


def _es_terms(query: str) -> list[str]:
    # A word never starts with "-": es.exe reads that as an option ("-export-txt FILE"
    # writes a file; hunt 2 2026-12-03). The word is still searched without it.
    # "Asha's notes" is saved as "Asha notes" or "Ashas notes": both hold "asha".
    words = [re.sub(r"'s$", "", w.lstrip("-")) for w in re.findall(r"[\w'&+.-]+", query.lower())]
    words = [w for w in words if w]
    exts = [_EXT_WORDS[w] for w in words if w in _EXT_WORDS]
    rest = [w for w in words if w not in _FILLER and w not in _EXT_WORDS]
    if not rest and exts:
        rest = [w for w in words if w in _EXT_WORDS and w not in ("pdf", "pdfs", "docx", "xlsx",
                                                                   "pptx", "csv", "txt", "mp3",
                                                                   "mp4", "mkv", "epub")][:1]
    # "chapter two" is also "Chapter 2" ("|" is Everything's "or").
    terms = list(dict.fromkeys(f"{w}|{NUMBERS[w]}" if w in NUMBERS else
                               f"{w}|{NUMBER_WORD[w]}" if w in NUMBER_WORD else w for w in rest))
    if exts:
        terms.append("ext:" + ";".join(dict.fromkeys(";".join(exts).split(";"))))
    return terms


def _near(query: str, terms: list[str]) -> list[str]:
    """Files with at least half of the words in their name, from Jarvis's own index: one
    word heard wrong or left out must not hide the file."""
    from . import files
    exts = {"." + e for t in terms if t.startswith("ext:") for e in t[4:].split(";")}
    words = [t.split("|") for t in terms if not t.startswith("ext:")]
    if files.SHARED is None or len(words) < 2:
        return []
    out = []
    for h in files.SHARED.search(query, "file", limit=20):
        name = Path(h.path).name.lower()
        hits = sum(any(w in name for w in alts) for alts in words)
        if hits * 2 >= len(words) and (not exts or Path(name).suffix in exts):
            out.append(h.path)
    return out


def find_file(query: str) -> str:
    from . import tools
    es = _get("es_path")()
    if not es:
        return NO_EVERYTHING
    terms = _es_terms(query)
    if not [t for t in terms if not t.startswith("ext:")]:
        raise tools.ToolError("Which file? Say its name.")
    try:
        # 1000, not 40 (2026-12-25): his newest 40 "report" files were nearly all app internals,
        # skipped below, so his own weren't in the list. No slower (about 0.15 s).
        code, out = _get("run")([es, "-n", "1000", "-sort", "date-modified-descending", *terms])
    except subprocess.TimeoutExpired:
        return "Everything didn't answer in time."
    except Exception as e:
        log.info("find_file: es.exe failed (%s)", type(e).__name__)
        return "Everything didn't answer."
    if code == 8 or code == 7:
        return "Everything isn't running. Start it, then ask again."
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        text = out.decode("mbcs", "replace")
    paths = [p.strip() for p in text.splitlines() if p.strip()]
    paths = [p for p in paths if not _SKIP_PATH.search(p + "\\")]
    head = "Found:"
    if not paths:
        paths, head = _near(query, terms), "No file has all of those words. The closest:"
    n = int(_cfg.get("find_results", 5))
    paths = paths[:n]
    if not paths:
        return tools.Failed(f"I couldn't find a file called \"{query}\".",
                            tried=[f"Everything search: {' '.join(terms)}"])
    _found.clear()
    _found.update(paths=paths, at=_get("clock")())
    lines = [f"{i}. {Path(p).name}  ({Path(p).parent})" for i, p in enumerate(paths, 1)]
    return head + "\n" + "\n".join(lines) + "\nSay \"open the first one\" to open one."


def _recent_found() -> list[str]:
    if not _found:
        return []
    if _get("clock")() - _found.get("at", -1e9) > float(_cfg.get("found_keep_s", 180)):
        return []
    return list(_found.get("paths") or [])


def _open_path_real(path: str):
    from .files import safe_to_open
    if not os.path.exists(path):
        return f"{Path(path).name} isn't there any more."
    if not safe_to_open(path):
        return "I only open folders, videos, music and documents."
    timing.effect()
    os.startfile(path)                                   # noqa: S606 (allowlisted types only)
    return None


def open_found(n: int):
    from .files import SAFE_EXT
    paths = _recent_found()
    if not paths:
        return "Search for a file first, then say which one to open."
    if not 1 <= n <= len(paths):
        return f"I found {len(paths)}: say a number from 1 to {len(paths)}."
    path = paths[n - 1]
    if Path(path).suffix and Path(path).suffix.lower() not in SAFE_EXT:
        return "I only open folders, videos, music and documents."
    return _open(path)


def _open(path: str) -> str:
    out = _get("open_path")(path)
    return out if out else f"Opened {Path(path).name}."


def open_latest(kind: str = "") -> str:
    """The newest file in his Downloads (of that kind: "pdf", "video"...)."""
    from .files import SAFE_EXT
    exts = {"." + e for e in _EXT_WORDS.get(kind, "").split(";") if e}
    found = []
    try:
        with os.scandir(_get("downloads")()) as it:
            for e in it:
                ext = Path(e.name).suffix.lower()
                if not e.is_file() or ext == ".tmp" or e.name.startswith("~$"):     # Office's lock file
                    continue
                # Of an unfinished one, the kind it will be ("ubuntu.iso.crdownload"), if it says.
                kind_of = Path(e.name[:-len(ext)]).suffix.lower() if ext in _UNFINISHED else ext
                if exts and kind_of not in exts and (kind_of or ext not in _UNFINISHED):
                    continue
                st = e.stat()
                if getattr(st, "st_file_attributes", 0) & 0x6 or (not st.st_size and ext not in _UNFINISHED):
                    continue                          # hidden, a system file, or empty
                found.append((max(st.st_mtime, st.st_ctime), e.path, ext))
    except OSError:
        return "I can't read your Downloads folder."
    if not found:
        return f"There's no {kind + ' ' if exts else ''}file in your Downloads folder."
    _, path, ext = max(found)
    if ext in _UNFINISHED:
        return "Your newest download isn't finished yet."
    if ext not in SAFE_EXT:
        return f"Your newest download is {Path(path).name}. I only open folders, videos, music and documents."
    return _open(path)


# ---- the real exits ----------------------------------------------------------------------

def _real_monitors():
    from .control import monitors
    return monitors


def _real_set_primary():
    from .displays import set_primary
    return set_primary


def _real_monitor_of():
    from .control import monitor_of
    return monitor_of


def _real_window_rect():
    from .eyes import window_rect
    return window_rect


_DDC: dict = {}
_BT: dict = {}


def _real_ddc():
    if "d" not in _DDC:
        _DDC["d"] = Ddc()
    return _DDC["d"]


def _real_bt():
    if "b" not in _BT:
        _BT["b"] = _Bt()
    return _BT["b"]


_REAL = {
    "monitors": _real_monitors,
    "monitor_of": _real_monitor_of,
    "front_hwnd": lambda: ctypes.windll.user32.GetForegroundWindow,
    "ddc": _real_ddc,
    "bt": _real_bt,
    "set_primary": _real_set_primary,
    "set_output": lambda: _set_output,
    "clip": lambda: _clip_real,
    "lock": lambda: _lock_real,
    "capture": lambda: _capture_real,
    "window_rect": _real_window_rect,
    "pictures": lambda: _pictures_real,
    "write": lambda: _write_real,
    "now": lambda: datetime.now,
    "clock": lambda: time.monotonic,
    "sleep": lambda: time.sleep,
    "run": lambda: _run_real,
    "es_path": lambda: _es_path_real,
    "open_path": lambda: _open_path_real,
    "downloads": lambda: lambda: Path.home() / "Downloads",
}


# ---- fixed phrases -----------------------------------------------------------------------

def _norm(text: str) -> str:
    from .commands import normalize
    t = normalize(text or "")
    t = re.sub(r"(\d)\s*(?:%|per ?cent)", r"\1 percent", t)
    return re.sub(r"\s+", " ", t).strip()


_PCT = r"(?P<lvl>\d{1,3}|(?!percent\b)[a-z]+(?: (?!percent\b)[a-z]+)?)(?: percent)?"
_TO = r"(?:to|at|on)"
_BRIGHT = r"(?:brightness|brightness level|backlight)"
def _level(word: str) -> int | None:
    from .commands import _word_number
    w = word.strip()
    if w in ("max", "maximum", "full", "highest", "hundred"):
        return 100
    if w in ("min", "minimum", "lowest", "zero"):
        return 0
    try:
        n = _word_number(w)
    except Exception:
        n = None
    if n is None and w.isdigit():
        n = int(w)
    return n if n is not None and 0 <= n <= 100 else None


_B_RULES = [
    # "set screen 1 brightness to 70", "screen 1 brightness 70", "brightness of screen 1 to 70"
    rf"(?:(?:set|put|change|make|turn) )?(?:the )?{_BRIGHT} (?:of |on |for )?(?P<scr>{_SCREEN}) (?:{_TO} )?{_PCT}",
    rf"(?:(?:set|put|change|make|turn) )?(?:the )?(?P<scr>{_SCREEN})(?:'s| ki)? {_BRIGHT} (?:{_TO} )?{_PCT}",
    rf"(?:(?:set|put|change|make|turn) )?(?:the )?{_BRIGHT} (?:{_TO} )?{_PCT}(?: (?:on|for) (?P<scr>{_SCREEN}))?",
    # "all screens to 30%", "set the middle screen to 40 percent brightness"
    rf"(?:(?:set|put|change|make|turn|dim|brighten) )?(?:the )?(?P<scr>{_SCREEN}) {_TO} (?P<lvl>\d{{1,3}}) percent(?: {_BRIGHT})?",
    rf"(?:(?:set|put|change|make|turn) )?(?:the )?(?P<scr>{_SCREEN}) {_TO} (?P<lvl>\d{{1,3}})(?: percent)? {_BRIGHT}",
    # The word brightness must be there (2026-12-25: "Full." and "put full on the third monitor" set 100%).
    rf"(?:(?:set|put|turn) )?(?:the )?(?=.*\b{_BRIGHT}\b)(?:{_BRIGHT} )?(?P<lvl>max|maximum|full|min|minimum|lowest|highest)(?: {_BRIGHT})?(?: (?:on|for) (?P<scr>{_SCREEN}))?",
]
_B_STEP = [
    # "dim the middle screen", "make screen 2 darker", "brighter", "turn down the brightness"
    rf"(?P<dir>dim|darken|brighten) (?:the )?(?P<scr>{_SCREEN})(?: a (?:bit|little))?",
    rf"(?:make )?(?:the )?(?P<scr>{_SCREEN}) (?:a (?:bit |little )?)?(?P<dir>dimmer|darker|brighter|lighter)",
    rf"(?:make it |a (?:bit |little )?)?(?P<dir>brighter|darker|dimmer)(?: please)?",
    rf"(?:turn |bring )?(?:the )?{_BRIGHT} (?P<dir>up|down)(?: (?:on|for|of) (?P<scr>{_SCREEN}))?(?: a (?:bit|little))?",
    rf"(?P<dir>increase|decrease|raise|lower|reduce|turn up|turn down) (?:the )?{_BRIGHT}(?: (?:on|for|of) (?P<scr>{_SCREEN}))?",
    rf"(?P<dir>increase|decrease|raise|lower|reduce|turn up|turn down) (?:the )?(?P<scr>{_SCREEN})(?:'s)? {_BRIGHT}",
    rf"(?:(?P<scr>{_SCREEN}) ki )?{_BRIGHT} (?P<dir>kam|badha|badhao|zyada|jyada|thodi kam|thoda kam|thodi zyada)(?: (?:karo|kar do|kardo|do|kar))?",
]
# How much, anywhere in those (2026-12-25: "down by 20" went to Claude, which has no brightness
# tool; "dim screen 2 a bit" went the full 30). Taken out first, the rest must fit _B_STEP.
_B_NUM = rf"(\d{{1,3}}|{_WORDNUM})(?: percent)?"
_B_AMOUNT = re.compile(rf" to {_B_NUM}(?= |$)| by {_B_NUM}(?= |$)|(?:(?<=brightness up)|(?<=brightness down)) {_B_NUM}$|"
                       r" (\d{1,3}) percent(?= (?:brighter|darker|dimmer))|"
                       r"(?:^| )(?:(a lot|much)|(a (?:little )?bit|a little|slightly))(?= |$)")
_B_RX = [re.compile(rf"^(?:{p})$") for p in _B_RULES]
_BS_RX = [re.compile(rf"^(?:{p})$") for p in _B_STEP]

_INPUT = r"(?P<inp>hdmi(?: ?(?:1|2|one|two))?|display ?port(?: ?(?:1|2|one|two))?|dp(?: ?(?:1|2))?|dvi(?: ?(?:1|2))?|vga|usb[ -]?c|type[ -]?c)"
_IN_RX = [re.compile(rf"^(?:{p})$") for p in (
    rf"(?:switch|change|set|put|move|flip) (?:the )?(?P<scr>{_SCREEN})(?:'s)? (?:input |source )?(?:to|over to|on) {_INPUT}(?: input)?",
    rf"(?:switch|change|set) (?:the )?(?:input|source) (?:of|on|for) (?P<scr>{_SCREEN}) to {_INPUT}(?: input)?",
    rf"(?:the )?(?P<scr>{_SCREEN})(?:'s)? (?:input|source) (?:to )?{_INPUT}",
    rf"(?P<scr>{_SCREEN}) (?:ko )?{_INPUT} (?:pe|par|par daal do|pe daal do|pe karo|kar do)",
)]

# "make my second monitor my main monitor", "change my primary monitor to my first one"
_HI_ORD = {"pehla": 1, "pehle": 1, "pahla": 1, "pahle": 1, "doosra": 2, "doosre": 2,
           "dusra": 2, "dusre": 2, "teesra": 3, "teesre": 3, "tisra": 3, "tisre": 3}
_TARGET = (rf"(?:{_SCREEN}"
           rf"|(?:the |my )?(?P<ord>first|second|third|fourth|1st|2nd|3rd|4th)(?: one)?"
           rf"|(?:the |my )?(?P<hi>{'|'.join(_HI_ORD)})(?: wala| wale)?(?: {_SCR})?"
           rf"|(?:number )?(?P<num>1|2|3|4|one|two|three|four)"
           rf"|(?P<it>this(?: one)?))")
_MAIN = r"(?:main|primary|default)"
_P_RX = [re.compile(rf"^(?:{p})$") for p in (
    # "make screen 2 the main one", "set the third one as my primary monitor"
    rf"(?:i want )?(?:(?:make|set|keep|put) )?{_TARGET} (?:(?:as|to be|to|into) )?"
    rf"(?:(?:the|my) )?(?:new )?{_MAIN}(?: (?:{_SCR}|one))?",
    # "change my primary monitor to my first one", "make my main display the second one"
    rf"(?:change|switch|set|make|shift|swap) (?:(?:the|my) )?{_MAIN}(?: {_SCR})? "
    rf"(?:(?:to|as|into) )?{_TARGET}",
    # "Make screen second the primary monitor" (his log)
    rf"(?:make|set) {_SCR} (?P<ord>first|second|third|fourth) (?:as )?(?:the |my )?"
    rf"(?:new )?{_MAIN}(?: (?:{_SCR}|one))?",
    # "Shift third monitor to my primary monitor": a screen can't move to a screen, so it
    # is which one is primary. Never "this": "move this to my main monitor" is a window.
    rf"(?:shift|switch|change|move|turn) (?:the |my )?(?:(?P<ord>first|second|third|fourth|"
    rf"1st|2nd|3rd|4th) {_SCR}|{_SCR} (?P<num>1|2|3|4|one|two|three|four)) "
    rf"(?:to|to be|as|into) (?:the |my )?(?:new )?{_MAIN}(?: (?:{_SCR}|one))",
    # "doosre monitor ko main bana do"
    rf"{_TARGET} ko {_MAIN}(?: {_SCR})? "
    rf"(?:bana do|banao|bana de|banado|bana|kar do|karo|kardo|set karo|set kar do)",
)]


def _primary_screen(t: str):
    """The screen a "make it the main display" request names ("1", "middle", "front"...)."""
    # A screen has to be named as one ("make 2 the default" could mean anything).
    if not re.search(rf"\b(?:{_SCR}s?|projector)\b", t):
        return None
    # "Make screen to the primary monitor", "set screen to as my primary": "two" (his log).
    t = re.sub(rf"^((?:make|set|it's make) {_SCR}) (?:to|too) (?=(?:as |the |my |main|primary))",
               r"\1 two ", t)
    t = re.sub(r"^it's (?=make )", "", t)
    for rx in _P_RX:
        m = rx.match(t)
        if not m:
            continue
        g = m.groupdict()
        if g.get("ord") or g.get("num"):
            return str(_NUM[g.get("ord") or g.get("num")])
        if g.get("hi"):
            return str(_HI_ORD[g["hi"]])
        if g.get("it"):
            return "front"
        spec = _screen_spec(m)
        if spec in ("main", "all"):          # not a screen to switch to
            continue
        if spec == "front" and not re.match(r"(?:this|the current|current) ", g.get("this") or ""):
            continue
        return spec
    return None


_HP_NOUN = (r"(?:bluetooth )?(?:headphones?|head phones?|earphones?|earbuds|ear buds|buds|airpods|"
            r"air pods|headset|neckband|bluetooth)")
_HP_RX = [re.compile(rf"^(?:{p})$") for p in (
    rf"(?P<op>connect|reconnect|disconnect|unplug) (?:to )?(?:my |the )?(?P<name>[a-z0-9][a-z0-9 .+-]{{0,30}}? )?{_HP_NOUN}",
    rf"(?P<op>connect|reconnect|disconnect) (?:to )?(?:my |the )?(?P<name>[a-z0-9][a-z0-9 .+-]{{0,30}}?) (?:over|via|on) bluetooth",
    rf"(?:my |the )?(?P<name>[a-z0-9][a-z0-9 .+-]{{0,30}}? )?{_HP_NOUN} (?P<op>connect|disconnect)(?: karo| kar do| kardo| kar)?",
)]

_LOCK_THING = r"(?:pc|computer|laptop|screen|system|windows|desktop|machine|workstation)"
_LOCK_RX = [re.compile(rf"^(?:{p})$") for p in (
    rf"(?:lock|lock up) (?:the |my |this )?{_LOCK_THING}(?: up)?",
    rf"(?:the |my )?{_LOCK_THING} (?:ko )?lock (?:karo|kar do|kardo|kar de|karde)",
    rf"(?:lock|lock up) (?:the |my |this )?{_LOCK_THING} (?:i'm|i am) (?:leaving|going|stepping away)",
)]

_ORD = {"second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4,
        "5th": 4, "sixth": 5, "seventh": 6, "eighth": 7, "ninth": 8, "tenth": 9}
_COPIED = r"(?:i copied|i had copied|i've copied|i have copied|was copied|i copied earlier)"
_BEFORE = r"(?:before|before that|before this|earlier|previously|just before|before the last one)"
_CLIP_RX = [re.compile(rf"^(?:{p})$") for p in (
    rf"(?:put|bring|get|give me|copy) (?:back )?(?:what|the thing|the text|the stuff|the item) {_COPIED} {_BEFORE}(?: back)?",
    rf"(?:put|bring|get) back (?:what|the thing|the text|the item) {_COPIED}(?: {_BEFORE})?",
    rf"paste (?:what|the thing|the text|the item) {_COPIED} {_BEFORE}",
    rf"(?:put back|bring back|get|give me|copy|paste)? ?(?:the |my )?(?P<ord>second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|seventh|eighth|ninth|tenth) (?:thing|item|text|one) (?:i copied|in (?:my |the )?clipboard(?: history)?)",
    rf"(?:put|bring|get|copy) (?:back )?(?:the |my )?previous (?:clipboard(?: item)?|copied (?:thing|item|text)|copy)",
    rf"(?:put|bring|get|copy) (?:back )?(?:the |my )?(?:clipboard|copied) (?:item )?{_BEFORE}",
    rf"(?:jo|joh) (?:maine|mene) pehle copy kiya (?:tha )?(?:wo|woh|vo) (?:wapas|vapas) (?:daal do|laao|lao|copy karo|kar do)",
)]

_SHOT = r"(?:take )?(?:a |another )?(?:screenshot|screen shot|screen grab|screencap|snapshot)"
_SHOT_RX = [re.compile(rf"^(?:{p})$") for p in (
    rf"{_SHOT}(?: of)? (?:the |this )?(?P<win>window|app|current window|active window)",
    rf"{_SHOT}(?: of)? (?P<scr>{_SCREEN})",
    rf"{_SHOT}(?: of)? (?:the )?(?P<all2>whole (?:screen|desktop)|everything|all of it|full screen)",
    rf"{_SHOT}",
    rf"(?:screenshot|capture) (?P<scr2>{_SCREEN}|this window)",
    rf"(?P<scr3>{_SCREEN} ka )?screenshot (?:le lo|lo|le|karo|kar do|kardo|le do|lena)",
)]

_FILEWORD = (r"(?:file|files|document|doc|docs|pdf|pdfs|word file|docx|excel|spreadsheet|sheet|"
             r"powerpoint|ppt|pptx|presentation|deck|slides|csv|txt|epub|resume|cv|video file|"
             r"mp3|mp4|mkv)")
_FIND_RX = [re.compile(rf"^(?:{p})$") for p in (
    rf"(?:find|search for|look for|locate|search) (?:the |a |my )?(?:file|document|pdf|doc) (?:called|named|titled) (?P<q>.{{1,80}})",
    rf"(?:find|look for|locate) (?:my |the )?(?P<q>.{{1,60}} {_FILEWORD})(?: file)?(?: on (?:my |the )?(?:pc|computer|drives))?",
    rf"where(?: is|'s| are) (?:my |the )?(?P<q>.{{1,60}} {_FILEWORD})(?: file)?",
    rf"where(?: is|'s) (?:the |my )?(?:file|document|pdf) (?:called|named) (?P<q>.{{1,80}})",
    rf"where(?: is|'s) (?:my |the )?(?P<q>resume|cv)",
    rf"(?:mera |meri )?(?P<q>.{{1,60}} {_FILEWORD}) (?:kahan|kaha) (?:hai|he)",
)]
_OPEN_RX = re.compile(r"^open (?:the )?(?P<n>first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|"
                      r"top|number (?:one|two|three|four|five|1|2|3|4|5))(?: one| result| file| match)?$")
_NEWEST = r"(?:last|latest|newest|most recent)"
_KIND = r"(?P<kind>pdf|word|excel|powerpoint|ppt|csv|video|movie|song|mp3)"
_LATEST_RX = [re.compile(rf"^(?:please )?open (?:up )?{p}$") for p in (
    rf"(?:the |my )?{_NEWEST} (?:{_KIND} )?download(?:ed (?:file|document|thing|one|(?P<kind2>pdf|video|movie|song)))?",
    rf"(?:the |my )?{_NEWEST} (?:file|document|thing|{_KIND}(?: file| document)?) (?:that )?(?:i|i've|i have) (?:just )?downloaded",
    rf"(?:the (?:file|thing) |what )(?:that )?(?:i|i've|i have) just downloaded",
)]
_OPEN_N = {"first": 1, "1st": 1, "top": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
           "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}

_NOT_FILE = re.compile(r"\b(?:phone|mobile|keys|wallet|charger|remote|mom|dad|car|glasses)\b")


_pending: dict = {}
ANSWER_S = 25.0        # Jarvis waits 15 s for an answer (a design rule); a little slack


def _ask_back(kind: str, options: dict) -> None:
    """Remember the choices of a question this module asked ("Which one: AirPods Pro,
    WH-1000XM4?"), so the answer alone ("the WH-1000XM4", "the second one") is matched."""
    _pending.clear()
    _pending.update(kind=kind, options=options, at=_get("clock")())


def _answer(t: str):
    if not _pending or _get("clock")() - _pending.get("at", -1e9) > ANSWER_S:
        return None
    opts = _pending["options"]
    names = list(opts)
    m = re.fullmatch(r"(?:the )?(first|second|third|fourth|1st|2nd|3rd|4th|one|two|three)"
                     r"(?: one)?", t)
    if m:
        i = {"first": 0, "1st": 0, "one": 0, "second": 1, "2nd": 1, "two": 1, "third": 2,
             "3rd": 2, "three": 2, "fourth": 3, "4th": 3}[m.group(1)]
        pick = names[i] if i < len(names) else None
    else:
        said = re.sub(r"\b(?:the|my|one|ones|please|input|headphones?|earbuds|buds)\b", " ", t)
        said = _squash(said)
        hits = [n for n in names if said and (said in _squash(n) or _squash(n) in said)]
        pick = hits[0] if len(hits) == 1 else None
        if pick is None:
            # Close but not exact ("HDMI one", "display port", "Sony headphones"):
            # jarvis.replypick's shared match, same words only (never by sound), a single
            # clear winner only ("the HDMI one" with two HDMI inputs asks).
            from . import replypick
            if replypick.is_reply(t):
                got = replypick.local(t, None, names, strict=True)
                pick = got.choice if got is not None else None
    if pick is None:
        return None
    return _pending["kind"], dict(opts[pick])


def _one(text: str):
    t = _norm(text)
    if not t:
        return None
    for rx in _B_RX:
        m = rx.match(t)
        if m:
            lvl = _level(m.group("lvl"))
            if lvl is None:
                continue
            g = m.groupdict()
            scr = g.get("scr")
            spec = _screen_spec(re.match(rf"^(?:{_SCREEN})$", scr)) if scr else "front"
            return "brightness", {"screen": spec, "level": lvl}
    how = list(_B_AMOUNT.finditer(t))
    how = how[0] if len(how) == 1 else None
    bare = (t[:how.start()] + t[how.end():]).strip() if how else t
    for rx in _BS_RX:
        m = rx.match(bare)
        if m:
            d = m.group("dir")
            down = bool(re.search(r"dim|dark|down|decrease|lower|reduce|kam", d))
            step = int(_cfg.get("dim_step" if d.startswith("dim") else "brightness_step", 15))
            if how:
                to, *by = (_level(x) if x else None for x in how.groups()[:4])
                by = next((n for n in by if n), None)
                step = by or int(_cfg.get("dim_step", 30) if how[5] else
                                 _cfg.get("brightness_step", 15) if how[6] else step)
                if not how[5] and not how[6] and by is None and to is None:
                    return None                     # "by 300"
            g = m.groupdict()
            scr = g.get("scr")
            spec = _screen_spec(re.match(rf"^(?:{_SCREEN})$", scr)) if scr else "front"
            if how and to is not None:
                return "brightness", {"screen": spec, "level": to}      # "down to 40"
            return "brightness", {"screen": spec, "step": -step if down else step}
    for rx in _IN_RX:
        m = rx.match(t)
        if m:
            spec = _screen_spec(re.match(rf"^(?:{_SCREEN})$", m.group("scr")))
            if spec in ("front", "all"):
                continue
            return "monitor_input", {"screen": spec, "input": m.group("inp")}
    spec = _primary_screen(t)
    if spec:
        return "primary_monitor", {"screen": spec}
    for rx in _HP_RX:
        m = rx.match(t)
        if m:
            op = m.group("op")
            name = (m.group("name") or "").strip()
            if re.search(r"\b(?:wifi|wi-fi|internet|network|hotspot|vpn|tv|phone|speaker)\b", name):
                return None
            return "headphones", {"op": "disconnect" if op in ("disconnect", "unplug") else "connect",
                                  "name": (name + " " + _hp_noun(t)).strip()}
    for rx in _LOCK_RX:
        if rx.match(t):
            return "lock_pc", {}
    for rx in _CLIP_RX:
        m = rx.match(t)
        if m:
            o = m.groupdict().get("ord")
            return "clipboard_back", {"n": _ORD.get(o, 1) if o else 1}
    for rx in _SHOT_RX:
        m = rx.match(t)
        if m:
            g = m.groupdict()
            if g.get("win") or g.get("scr2") == "this window":
                return "screenshot", {"target": "window"}
            if g.get("all2"):
                return "screenshot", {"target": "all"}
            scr = g.get("scr") or g.get("scr2") or (g.get("scr3") or "").replace(" ka", "")
            spec = _screen_spec(re.match(rf"^(?:{_SCREEN})$", scr.strip())) if scr else "front"
            return "screenshot", {"target": spec}
    m = _OPEN_RX.match(t)
    if m and _recent_found():
        w = m.group("n").replace("number ", "")
        n = _OPEN_N.get(w) or _NUM.get(w) or 1
        return "find_file", {"open": n}
    for rx in _LATEST_RX:
        m = rx.match(t)
        if m:
            g = m.groupdict()
            return "find_file", {"latest": True, "kind": g.get("kind") or g.get("kind2") or ""}
    for rx in _FIND_RX:
        m = rx.match(t)
        if m:
            q = m.group("q").strip()
            if _NOT_FILE.search(q):
                return None
            return "find_file", {"query": q}
    return None


def _hp_noun(t: str) -> str:
    m = re.search(r"\b(airpods|air pods|earbuds|buds|headset|neckband)\b", t)
    return m.group(1).replace("air pods", "airpods") if m else ""


def match(text: str, alt: str | None = None):
    """(action, args) for a clear PC-control request, else None. Every action here changes
    something except find_file, so a second hearing that clearly says something else
    makes it no match."""
    ans = _answer(_norm(text)) if text else None
    if ans:
        return ans
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip() and (got[0] != "find_file" or got[1].get("latest")):
        other = _one(alt)
        if got[0] == "primary_monitor":
            if other is not None and other != got:      # another screen or another action
                return None
        elif other is None or other[0] != got[0] or got[1].get("latest") and other != got:
            return None
    return got


def asks(text: str):
    return _answer(_norm(text)) or _one(text)


# ---- plans ------------------------------------------------------------------------------

def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from . import tools
    a = dict(args or {})
    _pending.clear()
    if not _on:
        return tools.Plan("PC controls", lambda: "PC controls are off.")

    def guarded(fn):
        def run():
            with _lock:
                return fn()
        return run

    if name == "brightness":
        spec = str(a.get("screen") or "front")
        lvl, step = a.get("level"), a.get("step")
        if lvl is None and step is None:
            raise tools.ToolError("Say a brightness from 0 to 100, or brighter / darker.")
        if lvl is not None and not (isinstance(lvl, int) and 0 <= lvl <= 100):
            raise tools.ToolError("Brightness goes from 0 to 100.")
        where = "all screens" if spec == "all" else ("this screen" if spec == "front" else
                                                     f"screen {spec}" if spec.isdigit() else
                                                     f"{spec} screen")
        how = f"{lvl}%" if lvl is not None else ("brighter" if step > 0 else "darker")
        return tools.Plan(f"☀  Brightness  ·  {where}  ·  {how}",
                          guarded(lambda: set_brightness(spec, lvl, step)))
    if name == "monitor_input":
        spec, inp = str(a.get("screen") or ""), str(a.get("input") or "")
        if not spec or spec == "front" or not inp:
            raise tools.ToolError("Say which screen and which input, like screen 1 to HDMI.")
        return tools.Plan(f"🖥  Screen {spec}  ·  {inp.upper()}", guarded(lambda: set_input(spec, inp)))
    if name == "primary_monitor":
        spec = str(a.get("screen") or "")
        if not spec:
            raise tools.ToolError("Say which screen to make your main display.")
        where = "this screen" if spec == "front" else (f"screen {spec}" if spec.isdigit()
                                                       else f"{spec} screen")
        return tools.Plan(f"🖥  Main display  ·  {where}",
                          guarded(lambda: set_primary_screen(spec)))
    if name == "headphones":
        op = a.get("op") if a.get("op") in ("connect", "disconnect") else "connect"
        nm = str(a.get("name") or "")[:60]
        return tools.Plan(f"🎧  {'Connect' if op == 'connect' else 'Disconnect'} headphones",
                          guarded(lambda: headphones(op, nm)))
    if name == "lock_pc":
        return tools.Plan("🔒  Lock the PC", lock_pc)
    if name == "clipboard_back":
        n = a.get("n", 1)
        if not isinstance(n, int) or not 1 <= n <= 24:
            raise tools.ToolError("Say which copied item, like the one before or the third one.")
        return tools.Plan("📋  Clipboard history", guarded(lambda: clipboard_back(n)))
    if name == "screenshot":
        target = str(a.get("target") or "front")
        return tools.Plan("📸  Screenshot", guarded(lambda: screenshot(target)))
    if name == "find_file":
        if a.get("latest"):
            kind = str(a.get("kind") or "")
            return tools.Plan("📂  Open the newest download", guarded(lambda: open_latest(kind)))
        if a.get("open"):
            n = int(a["open"])
            return tools.Plan(f"📂  Open result {n}", guarded(lambda: open_found(n)))
        q = str(a.get("query") or "").strip()[:120]
        if not q:
            raise tools.ToolError("Which file? Say its name.")
        return tools.Plan(f"🔎  Find  ·  {q}", guarded(lambda: find_file(q)))
    return None


COMMANDS = [
    {"bucket": "pc", "action": "brightness",
     "say": ["dim the middle screen", "screen 1 brightness 70", "all screens to 30%",
             "brighter", "turn down the brightness on screen 2", "brightness kam karo"],
     "does": "Changes a monitor's own brightness (DDC/CI), by your screen numbers.",
     "notes": ["works during games", "screen 3 (projector) may not allow it"]},
    {"bucket": "pc", "action": "monitor_input",
     "say": ["switch screen 1 to HDMI", "change the middle monitor to DisplayPort",
             "screen 2 input HDMI 2"],
     "does": "Switches a monitor's input, only to inputs it reports.",
     "notes": ["the screen may go dark for this PC until you switch it back"]},
    {"bucket": "pc", "action": "primary_monitor",
     "say": ["make my second monitor my main monitor",
             "change my primary monitor to my first one", "set screen 3 as primary",
             "make the middle monitor my main display", "make this my main monitor",
             "doosre monitor ko main bana do"],
     "does": "Makes one of your screens Windows' main display, like Settings > Display, "
             "without opening Settings.",
     "notes": ["screen numbers are yours: 1 right, 2 middle, 3 projector"]},
    {"bucket": "pc", "action": "headphones",
     "say": ["connect my headphones", "disconnect my headphones", "connect my Sony headphones",
             "reconnect my earbuds", "headphones connect karo"],
     "does": "Connects or disconnects paired Bluetooth headphones; after connecting, sound "
             "goes to them.",
     "notes": ["several paired: it asks which"]},
    {"bucket": "pc", "action": "lock_pc",
     "say": ["lock the PC", "lock my computer", "lock the screen", "pc lock kar do"],
     "does": "Locks Windows. Jarvis never unlocks; sleep, restart and shut down of the PC "
             "stay blocked.",
     "notes": []},
    {"bucket": "pc", "action": "clipboard_back",
     "say": ["put back what I copied before", "paste what I copied before that",
             "the second thing I copied", "the third item in my clipboard"],
     "does": "Puts an older item from Windows' clipboard history back on the clipboard; you "
             "press Ctrl+V.",
     "notes": ["passwords and codes are never shown", "needs clipboard history on (Win+V)"]},
    {"bucket": "pc", "action": "screenshot",
     "say": ["take a screenshot", "screenshot the middle screen", "take a screenshot of screen 1",
             "screenshot this window", "screenshot of all screens"],
     "does": "Saves a screenshot in Pictures\\Screenshots.",
     "notes": ["Jarvis's own box is never in it"]},
    {"bucket": "pc", "action": "find_file",
     "say": ["find the file called budget", "where is my resume pdf", "find my tax pdf",
             "open the first one", "open the last download"],
     "does": "Finds files by name with Everything and lists the top 5; opens one you pick.",
     "notes": ["needs Everything (voidtools)", "opens only videos, music, documents and folders"]},
]
