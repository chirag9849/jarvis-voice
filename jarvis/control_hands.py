"""Control mode's hands: act inside the page or app in front (design note, part D).

Claude names a thing by the id jarvis/control_see.py gave it (e7); this module does one action
on it and says what truly changed. Nothing here decides what he meant.

One action, in this order (Hands._act):
  1. The stop word and corrections (cancel), and his own mouse and keyboard: while he uses the
     PC nothing is done; after BUSY_S of that it gives up. He always wins.
  2. The control is read again, live: gone, disabled, or another name or kind than Claude saw
     ("Archive" became "Delete") = not touched.
  3. Which kind of step it is NOW (jarvis/control_kinds.py; owner's message 334, full access):
     A, ordinary or easy to take back: done at once.
     B, it reaches other people, money or safety, or can't be taken back: nothing is done; Done
        has a Step with one line that says exactly what will happen, read from the live page,
        and a fingerprint of it. go() does that one step, once, and only if all of it is still
        the same; else it asks anew.
     C, a password, a code, a card number, a CAPTCHA: the cursor goes to the box and he does it.
     A flat no is left for what can't be done: gone, covered, greyed out, no text box.
  4. The control's own accessibility action (Invoke, Value, Toggle, Select, RangeValue): it
     doesn't move his mouse and doesn't need the window in front. A real click only when the
     control has none, only while the point still belongs to it, and the cursor goes back.
     A thing that only the picture shows (Spot) has no control: a real click on its middle, judged by its words
     like a button, while it still looks the same and nothing covers it.
  5. Watching for the result (Settle) every 50 ms: done once something changed and then held
     still for 100 ms. No fixed wait. A click ends as Done.result, with what shows it in Done.seen:
     confirmed, something that matters changed (address, title, dialog, its own state, a box in use, new
     content, a video that plays; or what `expect` named); unconfirmed, only something moved; failed, nothing did.
  6. A press that showed nothing is made another way (_t_click): mouse, hover and its card, Enter. Only what
     comes to the same twice as once (_may_repeat), each time through 1 to 4 again, and never with a question.

Text goes in at once when he orders writing, filling, searching or a draft; without such words
of his (a page may have asked for it) it waits for his OK. No text goes out by itself: Enter in
a chat, a Send or a Post button always wait, with the words and to whom.

"Terminate" (cancel) is looked at before every key and click, also between two letters; keys and
buttons that are held are let go, and what was typed by then is told.

Downloads (owner's yes 2026-12-22): a document or picture he asks for comes at once, everything
else waits; the rules are jarvis/control_fetch.py. What arrived is checked and named; a file
that could be a program is opened only with his OK.

A step that was sent and whose end isn't known is `unsure` (Done), never a plain failure: it
must not be done again before a look. A dialog nobody expected holds the steps after it.

Desk is the Windows side; tests use a fake with the same methods.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

import numpy as np

from . import agent
from .control_parts import acted

log = logging.getLogger("jarvis")


DOCS = {"winword.exe", "notepad.exe", "wordpad.exe", "onenote.exe", "powerpnt.exe"}
RIGHT_DOWN, RIGHT_UP = 0x0008, 0x0010      # MOUSEEVENTF_RIGHTDOWN, _RIGHTUP


@dataclass
class Live:
    """One control as it is at this moment. Facts a control doesn't have are None."""
    name: str = ""
    role: str = ""                         # UI Automation's name: ButtonControl, EditControl ...
    rect: tuple = (0, 0, 0, 0)
    enabled: bool = True
    value: str | None = None
    readonly: bool | None = None
    password: bool = False
    ticked: bool | None = None
    chosen: bool | None = None
    opened: bool | None = None
    number: float | None = None
    low: float = 0.0
    high: float = 0.0
    lines: bool = False                    # a box that takes more than one line
    aid: str = ""
    cls: str = ""
    help: str = ""
    kind: str = ""                         # the app's own word for it ("search box")
    can: frozenset = frozenset()           # press tick choose open value range default
    does: str = ""                         # its default action, in the app's words ("click")

    def facts(self) -> tuple:
        return (self.name, self.enabled, self.value, self.ticked, self.chosen, self.opened,
                self.number)

    def said(self) -> str:
        return " ".join((self.name or self.aid or self.role.replace("Control", "")).split())


@dataclass(eq=False)
class Spot:
    """A thing that is only in the picture (canvas, a poster): its words, the control it is drawn on, and how it looked."""
    name: str
    rect: tuple
    Element: object = None
    pic: np.ndarray | None = None


# ---- his words -----------------------------------------------------------------------------


# ---- elements from part C ------------------------------------------------------------------------

def _control(see, eid: str):
    """(control, window, tooltip) for an id, found again NOW by part C, which gives an id to one
    control only and refuses private pages. Refused, with its reason, when it isn't there."""
    get = getattr(see, "element", None)
    el = get(eid) if callable(get) and eid else None
    if el is None:
        raise agent.Refused(f"There is no {eid or 'such element'}: list the elements again.")
    again = getattr(see, "refind", None)
    if not callable(again):
        return el.ref, int(getattr(el, "hwnd", 0) or 0), ""
    got = again(eid)
    if not got.ok:
        raise agent.Refused(got.why)
    raw = got.raw
    if raw is None:                                  # only the picture shows it: its words are in help
        if got.covered:
            raise agent.Refused(f"Something else covers {eid}, so I left it. List the elements again.")
        return Spot(got.help or el.name, tuple(got.rect)), int(el.hwnd or 0), got.help
    return (raw.control() if hasattr(raw, "control") else raw), int(el.hwnd or 0), \
        str(getattr(got, "help", "") or "")


# ---- the Windows side ----------------------------------------------------------------------

_IDS = {50000 + i: n + "Control" for i, n in enumerate(
    "Button Calendar CheckBox ComboBox Edit Hyperlink Image ListItem List Menu MenuBar MenuItem "
    "ProgressBar RadioButton ScrollBar Slider Spinner StatusBar Tab TabItem Text ToolBar ToolTip "
    "Tree TreeItem Custom Group Thumb DataGrid DataItem Document SplitButton Window Pane Header "
    "HeaderItem Table TitleBar Separator SemanticZoom AppBar".split())}
_P = {"role": 30003, "ltype": 30004, "name": 30005, "enabled": 30010, "aid": 30011, "cls": 30012,
      "help": 30013, "about": 30159, "password": 30019, "offscreen": 30022,
      "rect": 30001, "value": 30045, "readonly": 30046, "number": 30047, "low": 30049,
      "high": 30050, "fixed": 30048,
      "opened": 30070, "win": 30020, "chosen": 30079, "ticked": 30086, "aria": 30102,
      "default": 30100}
_CAN = {"press": 30031, "value": 30043, "range": 30033, "tick": 30041, "choose": 30036,
        "open": 30028}
_PATTERN = {"press": 10000, "value": 10002, "range": 10003, "open": 10005, "choose": 10010,
            "text": 10014, "tick": 10015, "into_view": 10017, "default": 10018, "scroll": 10004}
_INTERFACE = {"press": "Invoke", "value": "Value", "range": "RangeValue",
              "open": "ExpandCollapse", "choose": "SelectionItem", "text": "Text",
              "tick": "Toggle", "into_view": "ScrollItem", "scroll": "Scroll",
              "default": "LegacyIAccessible"}


_MORE_VK = {"insert": 0x2D, "delete": 0x2E, "win": 0x5B, "menu": 0x5D, "printscreen": 0x2C,
            **{f"f{i}": 0x6F + i for i in range(1, 13)}}


class _Client(threading.local):
    """UI Automation's client and the one-call read of a control, one set per thread (as
    jarvis/control_see.py has it)."""
    made = False

    def make(self) -> "_Client":
        if not self.made:
            import comtypes
            import comtypes.client
            try:
                comtypes.CoInitializeEx(0)
            except OSError:
                pass                                 # this thread was set up before
            self.core = comtypes.client.GetModule("UIAutomationCore.dll")
            self.ua = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                                   interface=self.core.IUIAutomation)
            self.all = self.ua.CreateCacheRequest()
            for pid in {*_P.values(), *_CAN.values()}:
                self.all.AddProperty(pid)
            self.made = True
        return self


class Desk(agent.Desktop):
    """agent.Desktop (window in front, title, address, clicks, keys) plus the controls' own
    actions. Every method is one step; the order and the checks are Hands'."""

    def __init__(self):
        super().__init__()
        self._client = _Client()

    def prepare(self) -> None:
        from . import eyes
        eyes._per_monitor_dpi()
        self._client.make()

    def _ua(self):
        return self._client.make().ua

    @staticmethod
    def _raw(ref):
        return getattr(ref, "Element", ref)          # a uiautomation.Control or the element

    def _pattern(self, ref, what: str):
        p = self._raw(ref).GetCurrentPattern(_PATTERN[what])
        if not p:
            raise RuntimeError(f"no {what} pattern")
        return p.QueryInterface(getattr(self._client.make().core,
                                        f"IUIAutomation{_INTERFACE[what]}Pattern"))

    def live(self, ref) -> Live | None:
        """Everything about the control in one call across to the app."""
        if isinstance(ref, Spot):
            on = self.live(ref.Element) if ref.Element is not None else None
            return on and Live(ref.name, "ButtonControl", ref.rect, on.enabled, help=on.name)     # judged as strictly as a button
        try:
            e = self._raw(ref).BuildUpdatedCache(self._client.make().all)
            get = lambda k: e.GetCachedPropertyValue(_P[k])
            can = {k for k, pid in _CAN.items() if e.GetCachedPropertyValue(pid) is True}
            r = e.CachedBoundingRectangle
            role = _IDS.get(int(get("role") or 0), "")
            aria = str(get("aria") or "").lower()
            if get("default") and not can & {"press", "tick", "choose", "open"}:
                can.add("default")
            return Live(
                str(get("name") or ""), role, (r.left, r.top, r.right, r.bottom),
                bool(get("enabled")), str(get("value") or "") if "value" in can else None,
                bool(get("readonly")) if "value" in can else None, bool(get("password")),
                {0: False, 1: True}.get(get("ticked")) if "tick" in can else None,
                bool(get("chosen")) if "choose" in can else None,
                get("opened") in (1, 2) if "open" in can and get("opened") != 3 else None,
                float(get("number")) if "range" in can else None,
                float(get("low") or 0) if "range" in can else 0.0,
                float(get("high") or 0) if "range" in can else 0.0,
                role == "DocumentControl" or "multiline=true" in aria or
                self._win32_lines(get("win"), str(get("cls") or "")), str(get("aid") or ""),
                str(get("cls") or ""), self._tip(get("help"), get("about")),
                str(get("ltype") or ""),
                frozenset(can - ({"range"} if get("fixed") else set())),
                str(get("default") or ""))
        except Exception:
            log.debug("hands: the control is gone", exc_info=True)
            return None

    @staticmethod
    def _tip(*texts) -> str:
        """The help text and the description (a web page's tooltip is there), each once."""
        return " / ".join(dict.fromkeys(" ".join(t.split()) for t in texts
                                        if isinstance(t, str) and t.strip()))

    @staticmethod
    def _win32_lines(win, cls: str) -> bool:
        """An old-style edit box with several lines (ES_MULTILINE)."""
        if not win or "edit" not in cls.lower():
            return False
        import ctypes
        return bool(ctypes.windll.user32.GetWindowLongW(int(win), -16) & 0x0004)

    def around(self, ref) -> list[tuple[str, str]]:
        """(role, name) of up to 3 parents, as agent.Desktop.labels_at gives them."""
        out = []
        try:
            walk, e = self._ua().ControlViewWalker, self._raw(ref)
            for _ in range(3):
                e = walk.GetParentElement(e)
                role = _IDS.get(e.CurrentControlType, "") if e else ""
                if not role or role in ("WindowControl", "PaneControl", "DocumentControl"):
                    break
                out.append((role, e.CurrentName or ""))
        except Exception:
            log.debug("hands: couldn't read what is around it", exc_info=True)
        return out

    def near(self, ref) -> list[str]:
        """The texts of the smallest part of the page around this control that says something: for
        a button of a notice, what the notice says."""
        walk, e = self._ua().ControlViewWalker, self._raw(ref)
        own = agent.norm_text(e.CurrentName or "")
        for _ in range(8):
            e = walk.GetParentElement(e)
            role = _IDS.get(e.CurrentControlType, "") if e else ""
            if not role or role in ("WindowControl", "DocumentControl"):
                break
            out = [e.CurrentName or "", *(n for _, n in self._names_in(e, 50020, 50005))]
            out = [t for t in out if t.strip() and agent.norm_text(t) != own]
            if sum(map(len, out)) >= 25:
                return out[:200]
        return []

    def row(self, ref) -> str:
        """The text of the list row this control sits in, "" when it is in none."""
        try:
            walk, e = self._ua().ControlViewWalker, self._raw(ref)
            for _ in range(4):
                e = walk.GetParentElement(e)
                role = _IDS.get(e.CurrentControlType, "") if e else ""
                if not role or role in ("WindowControl", "PaneControl", "DocumentControl"):
                    break
                if role in ("ListItemControl", "DataItemControl", "TreeItemControl"):
                    if e.CurrentName:
                        return e.CurrentName
                    kid, out = walk.GetFirstChildElement(e), []
                    while kid and len(out) < 8:
                        out.append(kid.CurrentName or "")
                        kid = walk.GetNextSiblingElement(kid)
                    return " | ".join(o for o in out if o)
        except Exception:
            log.debug("hands: couldn't read its row", exc_info=True)
        return ""


    def boxes(self, hwnd: int) -> list[tuple[str, str]]:
        """(name, what is in it) of the text boxes that show, for a mail's To and Subject."""
        out = []
        for ref, name, _ in self.controls(hwnd, "EditControl", "ComboBoxControl")[:40]:
            now = self.live(ref) if self.showing(ref) else None
            if now is not None and not now.password:
                out.append((name, now.value or ""))
        return out


    def drafts(self, hwnd: int) -> bool:
        """Does text of his stand in a box of this page? Three words or more, for a page number or a name is no draft; and no search."""
        from lab import gate
        return any(now is not None and not now.readonly and len((now.value or "").split()) > 2 and not gate.SEARCH.search(f"{name} {now.help} {now.aid}")
                   for ref, name, _ in self.controls(hwnd, "EditControl") for now in [self.live(ref)])

    def _names_in(self, e, *types) -> list[tuple]:
        """(role, name) of everything of these kinds in this part of the window."""
        ua, cond = self._ua(), None
        for t in types:
            c = ua.CreatePropertyCondition(30003, t)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        req = ua.CreateCacheRequest()
        req.AddProperty(30003)
        req.AddProperty(30005)
        arr = e.FindAllBuildCache(4, cond, req)
        got = (arr.GetElement(i) for i in range(arr.Length if arr else 0))
        return [(_IDS.get(x.CachedControlType, ""), x.CachedName or "") for x in got]


    def downloads_dir(self) -> str:
        """Windows' own Downloads folder, also when he moved it."""
        if not getattr(self, "_down", ""):
            self._down = os.path.join(os.path.expanduser("~"), "Downloads")
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\Windows\\"
                                    "CurrentVersion\\Explorer\\User Shell Folders") as k:
                    at = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
                at = os.path.expandvars(at)
                self._down = at if os.path.isdir(at) else self._down
            except Exception:
                log.debug("hands: no Downloads folder in the registry", exc_info=True)
        return self._down


    def do(self, ref, what: str) -> None:
        """The control's own action: press tick choose open shut focus default."""
        from . import timing
        timing.effect()
        acted()
        if what == "focus":
            return self._raw(ref).SetFocus()
        p = self._pattern(ref, "open" if what == "shut" else what)
        if what == "shut":
            p.Collapse()
        elif what == "open":
            p.Collapse() if p.CurrentExpandCollapseState == 1 else p.Expand()
        else:
            getattr(p, {"press": "Invoke", "tick": "Toggle", "choose": "Select",
                        "default": "DoDefaultAction"}[what])()

    def set_value(self, ref, text: str) -> None:
        from . import timing
        timing.effect()
        acted()
        self._pattern(ref, "value").SetValue(text)

    def show(self, ref) -> None:
        try:
            self._pattern(ref, "into_view").ScrollIntoView()
        except Exception:
            log.debug("hands: it can't scroll into view by itself", exc_info=True)

    def showing(self, ref) -> bool:
        try:
            return not self._raw(ref).CurrentIsOffscreen
        except Exception:
            return False

    def _same(self, a, b) -> bool:
        return bool(self._ua().CompareElements(self._raw(a), self._raw(b)))

    def owns(self, ref, x: int, y: int) -> bool:
        """What is at this point is the control or something inside it."""
        from ctypes import wintypes
        if isinstance(ref, Spot) and self.moved(ref):
            return False
        try:
            e, walk = self._ua().ElementFromPoint(wintypes.POINT(x, y)), \
                self._ua().ControlViewWalker
            for _ in range(8):
                if not e:
                    return False
                if self._same(e, ref):
                    return True
                e = walk.GetParentElement(e)
        except Exception:
            log.debug("hands: couldn't read what is at the point", exc_info=True)
        return False


    def focused_ref(self):
        try:
            return self._ua().GetFocusedElement()
        except Exception:
            return None

    def has_focus(self, ref) -> bool:
        try:
            if self._raw(ref).CurrentHasKeyboardFocus:
                return True
            at = self.focused_ref()                      # a date box hands the keyboard to its day, month or year
            return self._same(at, ref) or any(self._same(at, part) for part in self._below(ref, 50016))
        except Exception:
            return False

    def parts(self, ref) -> list[str]:
        """The names of a date box's day, month and year, in its own order. Any other box: none."""
        try:
            return [str(p.CurrentName) for p in self._below(ref, 50016)]
        except Exception:
            return []

    def _below(self, ref, *types) -> list:
        ua = self._ua()
        cond = None
        for t in types:
            c = ua.CreatePropertyCondition(30003, t)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        arr = self._raw(ref).FindAll(4, cond)                    # everything inside it
        return [arr.GetElement(i) for i in range(min(arr.Length if arr else 0, 300))]

    def options(self, ref) -> list[tuple[object, str]]:
        """The entries of a drop-down (opened for it when that is the only way)."""
        got = self._below(ref, 50007)
        if not got:
            self.do(ref, "open")
            end = time.monotonic() + 0.6
            while not got and time.monotonic() < end:
                time.sleep(0.03)
                got = self._below(ref, 50007)
        return [(e, e.CurrentName or "") for e in got]


    def controls(self, hwnd: int, *roles) -> list[tuple[object, str, str]]:
        """(control, name, role) of everything of these kinds in the window, on or off screen."""
        return [c[:3] for c in self.inside(self._ua().ElementFromHandle(hwnd), *roles)]

    def inside(self, ref, *roles) -> list[tuple]:
        """(control, name, role, its place) of everything of these kinds in this part of the window."""
        ua, ids = self._ua(), [k for k, v in _IDS.items() if v in roles]
        req = ua.CreateCacheRequest()
        for k in ("name", "role", "rect"):
            req.AddProperty(_P[k])
        cond = None
        for i in ids:
            c = ua.CreatePropertyCondition(30003, i)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        arr = self._raw(ref).FindAllBuildCache(4, cond, req)
        out = []
        for i in range(min(arr.Length if arr else 0, 2000)):
            e = arr.GetElement(i)
            r = e.CachedBoundingRectangle
            out.append((e, e.CachedName or "", _IDS.get(e.CachedControlType, ""), (r.left, r.top, r.right, r.bottom)))
        return out

    def strip(self, ref, hwnd: int) -> tuple:
        """The row that this is, or is in: (it, its place on the screen, has it a scroll bar for sideways?). None: the page."""
        top = self._ua().ElementFromHandle(hwnd)
        place = lambda e: tuple(getattr(e.CurrentBoundingRectangle, k) for k in ("left", "top", "right", "bottom"))
        bar = lambda e: e.GetCurrentPropertyValue(30034) is True and e.GetCurrentPropertyValue(30057) is True
        if ref is None:
            e = next(iter(self._below(top, 50030)), top)
            return e, place(e), bar(e)
        e = self._raw(ref)
        own, wide = place(e), None
        for _ in range(7):
            role = _IDS.get(e.CurrentControlType, "") if e else ""
            if not role or role in ("WindowControl", "DocumentControl"):
                break
            at = place(e)
            if bar(e):
                return e, at, True
            if wide is None and (role == "ListControl" or at[2] - at[0] >= 3 * (own[2] - own[0])):
                wide = e, at, False
            e = self._ua().ControlViewWalker.GetParentElement(e)
        return wide or (self._raw(ref), own, False)

    def slide(self, ref, to: str) -> None:
        """One page along the row, by its own scroll bar."""
        from . import timing
        timing.effect()
        acted()
        p = self._pattern(ref, "scroll")
        view = p.CurrentHorizontalViewSize
        by = 85 * view / max(1.0, 100 - view) * (1 if to == "right" else -1)
        p.SetScrollPercent(max(0.0, min(100.0, p.CurrentHorizontalScrollPercent + by)), -1.0)

    def _page_text(self, hwnd: int, text: str):
        ua = self._ua()
        for e in self._below(ua.ElementFromHandle(hwnd), 50030)[:3]:
            try:
                hit = self._pattern(e, "text").DocumentRange.FindText(text, False, True)
                if hit:
                    return hit
            except Exception:
                continue
        return None

    @staticmethod
    def _called(things: list, name: str):
        """The thing with this name, else the first whose name has it as whole words."""
        w = agent.norm_text(name)
        named = [(c, agent.norm_text(c[1])) for c in things]
        return next((c for c, n in named if w and n == w), None) or next((c for c, n in named if w and f" {w} " in f" {n} "), None)

    def _heading(self, hwnd: int, text: str):
        """The heading that says this. The words alone stand first in a page's list of contents, which is no place to go to."""
        try:
            ua = self._ua()
            got = ua.ElementFromHandle(hwnd).FindAll(4, ua.CreatePropertyCondition(30101, "heading"))
            some = [got.GetElement(i) for i in range(min(got.Length if got else 0, 300))]
            hit = self._called([(e, e.CurrentName or "") for e in some], text)
            return hit and hit[0]
        except Exception:
            log.debug("hands: couldn't read the headings", exc_info=True)
            return None

    def text_at(self, hwnd: int, text: str) -> str:
        """Is this text on the page: "showing", "there" (further down or up), ""."""
        head = self._heading(hwnd, text)
        if head is not None:
            return "showing" if self.showing(head) else "there"
        try:
            hit = self._page_text(hwnd, text)
            if not hit:
                return ""
            r = list(hit.GetBoundingRectangles() or ())          # left, top, width, height
            l, t, rr, b = self.rect(hwnd)
            on = any(t <= r[i + 1] and r[i + 1] + r[i + 3] <= b and r[i + 3] > 0 and l <= r[i] < rr
                     for i in range(0, len(r) - 3, 4))
            return "showing" if on else "there"
        except Exception:
            log.debug("hands: couldn't search the page", exc_info=True)
            return ""

    def show_text(self, hwnd: int, text: str) -> None:
        head = self._heading(hwnd, text)
        hit = None if head is not None else self._page_text(hwnd, text)
        if head is not None:
            self.show(head)
        elif hit:
            hit.ScrollIntoView(True)


    # stop(): looked at right before every key, click and notch. What Windows gets is always the
    # key or button going down and up again in one piece, so nothing is left held.

    def type_text(self, text: str, stop=None) -> int:
        """How many characters were typed."""
        for n, c in enumerate(text):
            if stop is not None and stop():
                return n
            acted()
            agent._send(agent.key_inputs(["shift"], "enter") if c == "\n" else agent.unicode_inputs(c))       # ChatGPT's box sends at a bare Enter
        return len(text)

    def press(self, mods: list[str], key: str) -> None:
        acted()
        vks = [{**agent.VK, **_MORE_VK}[m] for m in mods]
        if key in _MORE_VK or "win" in mods:
            vk = _MORE_VK.get(key) or agent._vk_of(key)[0]
            keys = [agent._key_input(m, False) for m in vks] + [
                agent._key_input(vk, False), agent._key_input(vk, True)] + [
                agent._key_input(m, True) for m in reversed(vks)]
        else:
            keys = agent.key_inputs(mods, key)
        try:
            agent._send(keys)
        except Exception:                            # half of it arrived: let go of all of them
            for vk in vks:
                try:
                    agent._send([agent._key_input(vk, True)])
                except Exception:
                    log.debug("hands: a key could not be released", exc_info=True)
            raise
        time.sleep(0.03)

    def click(self, x: int, y: int, count: int = 1, stop=None, right: bool = False) -> bool:
        """False: stopped before the click."""
        self.set_cursor(x, y)
        time.sleep(0.05)
        if stop is not None and stop():
            return False
        acted()
        both = [agent.INPUT(type=agent.INPUT_MOUSE) for _ in range(2 * count)]
        down, up = (RIGHT_DOWN, RIGHT_UP) if right else (agent.MOUSE_DOWN, agent.MOUSE_UP)
        for i, e in enumerate(both):
            e.u.mi = agent._MOUSEINPUT(0, 0, 0, up if i % 2 else down, 0, 0)
        agent._send(both)
        time.sleep(0.05)
        return True

    def wheel(self, hwnd: int, to: str, pages: float, stop=None, at: tuple | None = None) -> None:
        """Scroll with the wheel over the middle of the window, or of a part of it (at); the cursor goes back. Top and
        end are ctrl+home / ctrl+end's job, done with the page's own scroll bar."""
        if to in ("top", "end"):
            if self._scroll_all(hwnd, 0.0 if to == "top" else 100.0):
                return
            pages = 20
        from . import inputwatch, scroll
        l, t, r, b = at or self.rect(hwnd)
        old, spot = self.cursor(), ((l + r) // 2, (t + b) // 2)
        self.set_cursor(*spot)
        n = scroll.notches_for(r - l if to in ("left", "right") else b - t)
        left = max(1, round(n * pages))
        inputwatch.own("any")                        # not his
        while left > 0 and not (stop is not None and stop()):
            acted()
            agent.eyes._scroll({"top": "up", "end": "down"}.get(to, to), min(left, 10))
            left -= 10
        time.sleep(0.02)
        if self.cursor() == spot:
            self.set_cursor(*old)

    def _scroll_all(self, hwnd: int, percent: float) -> bool:
        try:
            for e in self._below(self._ua().ElementFromHandle(hwnd), 50030, 50008)[:5]:
                if not e.GetCurrentPropertyValue(30034):
                    continue
                p = self._pattern(e, "scroll")
                if p.CurrentVerticallyScrollable:
                    p.SetScrollPercent(-1.0, percent)
                    return True
        except Exception:
            log.debug("hands: no scroll bar of its own", exc_info=True)
        return False

    def selected_files(self, hwnd: int) -> list[str]:
        """What is selected in this folder window."""
        try:
            import comtypes.client
            shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
            for w in shell.Windows():
                if int(w.HWND) == int(hwnd):
                    items = w.Document.SelectedItems()
                    return [str(items.Item(i).Path) for i in range(items.Count)]
        except Exception:
            log.debug("hands: couldn't read the folder's selection", exc_info=True)
        return []

