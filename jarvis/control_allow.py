"""Control mode's "allowed" (owner's messages 334 and 335, 22 Dec 2026): the one place that holds a
step waiting for it and decides whether what he said counts.

- One step at a time, exactly as the part described it from the live page, for WITHIN_S. It dies
  with "terminate", with any other order, and when the thing on the screen has changed. One
  "allowed" is one step.
- "Allowed" counts only when the main hearing has it and the second doesn't contradict it, when
  it came from the room and not from the PC's own speakers, and when it was said after the step
  was shown and after the last reading of a page.
- Said inside the order ("send it to Asha, allowed") it counts for one step, never for money or
  deleting for good, and only when his own words name what that step really acts on: the file,
  person or app as the PC has it, not as Claude picked it. Nothing named, two that fit,
  "everything", "these": the box shows the real thing and waits for a fresh "allowed".
- A file must have been in a list (find_files) and be the only one with the name he said. A
  folder with things in it is always asked.
- Money and deleting for good need the whole line, made from the step ("allowed, pay 500 to
  Ramesh"; jarvis.control_line), and his own voice in that clip (jarvis.control_voice). Anything
  but a clear "yes" from both is a no, also when a check isn't there: asked once more, then over.

Normal Jarvis keeps its "allowed, allowed" (jarvis.agent); nothing here is used outside the mode.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import PureWindowsPath

from . import agent, control_doubt, control_line, control_meant, control_order, control_save, control_tier
from .control_parts import Done, Step
from .control_words import NOES, in_full, refused, roman

log = logging.getLogger("jarvis")

WITHIN_S = 60.0
TRIES = 3                    # times it is asked for the same step, unclear answers included
GRAVE_TRIES = 2              # money and for good: asked once more, then nothing is done
# Why an answer didn't do: (said before asking again, said when it is over).
_WHY = {"unclear": ("I didn't catch that.", "I didn't catch it, nothing was done."),
        "voice": ("I couldn't be sure it was you.", "I couldn't be sure it was you, nothing was done."),
        "amount": ("I heard another amount or number.", "I didn't hear the right amount, nothing was done."),
        "name": ("I didn't hear the name.", "I didn't hear the right name, nothing was done."),
        "not_his": ("", "That didn't sound like your voice, nothing was done.")}
CHECKING_S = 0.5             # his voice takes longer than this to check: the box says so
RATE = 16000

_YES = re.compile(rf"^(?:(?:yes|yeah|yep|ok|okay|haan|han|ji|hey|jarvis|please|sure) )*"
                  rf"{agent._ALLOW}(?: (?:and )?{agent._ALLOW}){{0,2}}(?: (?P<rest>.*))?$")
_SMALL = frozenset("""yes yeah yep ok okay haan han ji hey jarvis please sure it that this them go
ahead do now just and the a an to for of in on at with my his her their is by rupees rs ko
karo kar do""".split())
_AT_END = re.compile(r"^(?P<rest>.*\S)\s*[,.;:!]\s*(?:and\s+)?allow(?:ed)?[\s.!]*$", re.I | re.S)
_AT_START = re.compile(r"^\W*(?:(?:hey )?jarvis\W+)?allow(?:ed)?\s*[,.;:!]\s*(?P<rest>\S.*)$", re.I | re.S)
_REPLY = re.compile(r"\b(?:yes|no|ok|okay|is|are|was|not|be|say|says|said|haan|nahi)\W*$", re.I)


# At a program's save question, and only there: his words for the very thing it does, and those for the
# opposite, which "allowed" never covers ("allowed, save it").
_SAVE_ASKED = re.compile(r"^Close .* without saving\? .*isn't saved is lost", re.S)
_SAVE = re.compile(r"\b(?:(?:press|click|tap|hit|choose|just) (?:on )?)?(?:(?:do not|dont) save(?: (?:it|them|"
                       r"(?:the |my )?changes))?|(?:without|bina) sav(?:e|ing)(?: (?:it|kiye|kiya|kare))?|"
                       r"save (?:mat|nahin?) kar\w*)\b")
_SAVE = re.compile(r"\b(?:sav(?:e|es|ed|ing)|keep|rakh\w*)\b")

def saves(said) -> bool:
    """Do his words say that the work is to be saved, and none of them that it is not (control_save)?"""
    return control_save.wish(said) == "save"


def only_closes(line: str) -> bool:
    """Is it "Close Paint?" and nothing more? What would be lost stands behind it or in it ("... isn't sent yet",
    "without saving"): such a closing keeps its "allowed"."""
    return re.fullmatch(r"Close .+\?", line.strip()) is not None and not re.search(r"\? \S|without saving", line)


def loses_work(line: str) -> bool:
    """Is this the step that closes a document without saving it?"""
    return bool(_SAVE_ASKED.search(line))


_STILL_OPEN = re.compile(r"still open with unsaved work\. Save (?:it|them), or close (?:it|them) without saving\?")


def told_to_lose(done: Done, said) -> bool:
    """Jarvis itself asked "Word "Cover letter.docx" is still open with unsaved work. Save it, or close it without
    saving?" and these words say that it need not be saved: that is the answer, for that document and nothing
    else. More in his words than that and a plain "close it" ("don't save it i will do it"; the commas get lost), a
    doubt, or a question of anybody else: he is asked."""
    step, asked = done.step, str(getattr(said, "asked", "") or "")
    m = re.match(r"Close (.+) in .+? without saving\?", step.line) if step is not None and not grave(step) else None
    if m is None or not _STILL_OPEN.search(asked) or f'"{m[1]}"' not in asked or getattr(said, "unsure", False) or \
            not getattr(said, "room", True):
        return False
    mine = [re.sub(r"^\W*(?:no|nope|nah|nahin?)\b\W*(?=\w)", "", h, flags=re.I)      # "no" to "Save it?", then the word itself
            for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip()]
    return all(control_save.wish(h) == "lose" and not refuses(control_save.without(h)) and
               not other_words(control_save.without(h), step.line) and _just_close(control_save.beside(h), step.line) for h in mine)


def _just_close(rest: str | None, line: str) -> bool:
    """Nothing, a yes, or "close it" / "close the cover letter"."""
    if rest is None:
        return False
    ws = [w for w in rest.split() if w not in ("and", "aur", "please", "ji", "just", "allowed", "allow")]
    if not ws or all(w in ("yes", "yeah", "ok", "okay", "haan", "han") for w in ws):
        return True
    name = {"the", *in_full(line.split(" without saving")[0])} - {"close", "in"}
    return control_doubt.agrees(" ".join(ws)) or control_doubt.agrees(" ".join(w for w in ws if w not in name))


SAVE_FIRST = "Save the changes"      # ... when his words leave it open: the question names both ways


def _plain(text) -> str:
    t = re.sub(r"\bala+u+d\b", "allowed", roman(text).lower().replace(chr(0x2019), "'"))
    t = re.sub(r"(?<=\d),(?=\d)", "", t)         # 1,499 is one number
    return " ".join(re.sub(r"[^\w' ]+", " ", t).split())


def _read(text, line: str) -> str:
    """One hearing: "yes", "no" (a no in it), "unclear" (more than the line says: a correction,
    not a yes), or "" (something else)."""
    t = _plain(text)
    if not t:
        return ""
    if _SAVE_ASKED.search(line):
        t = control_save.without(text)
        if _SAVE.search(t):
            return "unclear" if re.search(agent._ALLOW, t) else ""
    m = _YES.match(t)
    rest = (m.group("rest") or "") if m else t
    if refused(rest, line):                      # one that he only reads out is none
        return "no"
    if not m:
        return ""
    return "unclear" if other_words(rest, line) else "yes"


def other_words(text, line: str) -> list[str]:
    """What his answer says that the box doesn't: a name, a number, a thing or a verb."""
    rest = re.sub(rf"\b{agent._ALLOW}\b", " ", _plain(text))
    return [w for w in control_line.outside(rest, line) if w not in _SMALL and not control_order.orders(w, line)]


def says(text, alt="", line: str = "") -> str:
    """Do these words allow the step `line`? "yes", "no", or "unclear" (ask again)."""
    a = _read(text, line)
    if not _plain(alt):
        return a or "other"
    b = _read(alt, line)
    if "no" in (a, b):
        return "no"
    if "unclear" in (a, b):
        return "unclear" if a else "other"
    if a == "yes":
        return "yes" if b == "yes" or agent.ALLOWISH.search(str(alt)) else "unclear"
    if b == "yes":
        return "unclear" if agent.ALLOWISH.search(str(text or "")) or \
            len(_plain(text).split()) <= 2 else "other"
    return "other"


_ASKS = re.compile(r"^(?:\W*(?:hey|jarvis|ok|okay|wait|but|and|so|um|uh|arre|acha|sorry)\b)*\W*(?:what|why|how|when|who|which|where|is|are|does|do(?! it| that| this| not)|"
                   r"will|would|should|must|can|could|kya|kyu\w*|kyo\w*|kaise|kab|kaun)\b|\b(?:matlab|mean(?:s|ing)?|kya hai|kya hota|kyu\w*|kyo\w*|kaise)\b", re.I)


def asks_about(text, alt="") -> bool:
    """"What does allowed mean", "do I have to say allowed": a question about the word is no answer, and no yes."""
    for t in (str(text or ""), str(alt or "")):
        if agent.ALLOWISH.search(roman(t)) and _ASKS.search(roman(t)):
            return True
    return False


def in_order(text, alt="") -> bool:
    """Did he put "allowed" in the order itself ("send it to Asha, allowed")? A word of its
    own, set off from the rest; "smoking is allowed" in a message is no such thing."""
    if agent.allowed_ahead(text) is not None:
        return not _plain(alt) or agent.ALLOWISH.search(str(alt)) is not None
    m = _AT_END.match(str(text or "")) or _AT_START.match(str(text or ""))
    if m is None or m.re is _AT_END and _REPLY.search(m.group("rest")) or \
            m.re is _AT_START and refuses(" ".join(in_full(m.group("rest"))[:1])) or \
            not re.search(r"\w\W+\w", m.group("rest")):
        return False
    return not _plain(alt) or agent.ALLOWISH.search(str(alt)) is not None


def refuses(text) -> bool:
    """Is there a no in it?"""
    return not NOES.isdisjoint(in_full(text))


def grave(step: Step | None) -> bool:
    return step is not None and (step.money or step.for_good)


def line_of(done: Done) -> str:
    step = done.step
    return f"{step.line}{step.also}" if step is not None and step.line else done.ask


def full_line(done: Done) -> str:
    """What he is asked to say for money or for good, else just the word."""
    return f"allowed, {control_line.phrase(done.step).text}" if grave(done.step) else "allowed"


def shown_line(done: Done) -> str:
    """The step as the box shows it; for money and for good with the line he says."""
    line = line_of(done).rstrip("?. ")
    if loses_work(line):
        line = re.sub(r"\? If you (?:press )?don't save, what", "? Then what", line) + "; to keep it, say \"save it\""
    return f"{line}. Say: \"{full_line(done)}\"" if grave(done.step) else line


def again(got: str, tries: int, done: Done, heard="") -> tuple[bool, str] | None:
    """His answer didn't settle the step: (is he asked again?, what he is told). None: it did,
    or it wasn't an answer to it. heard: his answer, to tell him what was different in it."""
    if got not in _WHY:
        return None
    more = got != "not_his" and tries < (GRAVE_TRIES if grave(done.step) else TRIES)
    other = other_words(heard, line_of(done)) if got == "unclear" and _YES.match(_plain(heard)) else ()
    if more and other:
        return True, f"I heard \"{' '.join(other[:6])}\", which isn't in this. Is it still right?"
    if more or grave(done.step):
        return more, _WHY[got][not more]
    return False, f"Not done: {line_of(done)}."


def warm() -> None:
    """The mode opens: the voice check loads in the background."""
    _voice("warm")


def forget() -> None:
    _voice("forget")


def _voice(what: str) -> None:
    try:
        from . import control_voice
        getattr(control_voice, what)()
    except Exception as e:                       # then every answer of it is "unsure"
        log.warning("control mode: the voice check isn't there (%s)", type(e).__name__)


def ahead_counts(done: Done, said, read_at: float, listed=(), now=None) -> bool:
    """May the "allowed" that came with the order be used for this step? read_at: when a page
    was last read; what was allowed before that may rest on nothing he has seen. listed: the
    file lists of this session (Listed). now: what is in front at this moment. There is one gate,
    with or without a look: control_order.ordered must find every part of the step in his own
    words. Then a reading made for this very order (said.looks) doesn't end it either, and a
    second step may use it too when he named its thing as well."""
    if not getattr(said, "allowed", False) or \
            getattr(said, "unsure", False) or not getattr(said, "room", True) or grave(done.step):
        return False
    at, step = float(getattr(said, "at", 0.0) or 0.0), done.step
    if step is None or step.full or step.must and not getattr(said, "gave", False) and control_tier.few():
        return False
    used = getattr(said, "used", False)
    if at <= read_at and read_at not in getattr(said, "looks", ()) or used and not _another(step, said):
        return False
    if step.files:                               # from a list: one he named, and no page was read
        return at > read_at and len(step.files) == 1 and not _MANY & set(_words(said)) and \
            control_order.deletes(PureWindowsPath(step.files[0]).stem, said) and \
            named_one(step.files[0], said, listed, at)
    if not control_order.ordered(step, said, getattr(said, "began", None), now) or \
            step.now is None and not _NO_PAGE.match(step.line) or changed(done):
        return False
    if step.whole:
        return bool(step.targets)
    his = Counter(control_order.without_label(step, said)) - Counter(_words(step.text)) - (
        control_order.dictated(said) if step.line.startswith("Press ") else Counter())
    if _MANY & set(his):
        return False
    his = Counter(_words(said)) - Counter(_words(step.text))
    if any(x.at >= at for x in listed):
        return False
    return bool(step.targets) and all(
        control_order.of_label(t, step, said) or
        any(_named(n, set(his), step.among) for n in ((t,) if isinstance(t, str) else t))
        for t in step.targets)


# These look at the PC itself right before they act, and no page has a say in them.
_NO_PAGE = re.compile(r"Close |Turn the PC off|Restart the PC|Sign out of Windows")


def _things(step: Step) -> set:
    return {w for t in (*step.targets, *(PureWindowsPath(f).stem for f in step.files))
            for n in ((t,) if isinstance(t, str) else t) for w in _words(n)}


def _another(step: Step, said) -> bool:
    """Is this for another thing than every step his "allowed" was used for?"""
    spent = getattr(said, "spent", ())
    return bool(spent) and _things(step) and not any(_things(step) & x for x in spent)


def used(done: Done, said) -> None:
    """The "allowed" of the order went into this step."""
    said.used, said.spent = True, (*said.spent, _things(done.step))


def _words(text) -> list[str]:
    t = re.sub(r"(?<=[a-z])(?=[A-Z])|[_\W]+", " ", roman(text))
    return t.lower().split()


def _named(name: str, his: set, among=()) -> bool:
    """Did he say this whole name, and is it the only one of its kind that his words fit?"""
    mine = set(_words(name))
    others = [set(_words(o)) for o in among if o != name]
    return bool(mine) and not mine & _ORDER and mine <= his and \
        not any(mine <= o or o and o <= his for o in others)


@dataclass(frozen=True)
class Listed:
    """What one find_files showed: names only, nothing of what is in the files."""
    at: float
    paths: tuple
    asked: str = ""              # the words and the folder it looked for
    whole: bool = True           # False: there may be more than it showed


# Words of an order. A file whose own name has one ("allowed delete everything.txt") is never
# taken for the one he named: his order itself would match it.
_ORDER = frozenset("""allow allowed allows delete deleted remove trash bin recycle erase discard clear
everything all every any both file files folder folders yes terminate stop""".split())
# More than one thing, or none in particular: never settled by an "allowed" in the order.
_MANY = frozenset("""everything all every each any anything both these those whole entire rest sab
sabhi sabko saare sare saari sari poora pura""".split())


def named_one(path: str, said, listed, at: float = 0.0) -> bool:
    """Is this the one file that his own words name? Every word of its name was said, and no
    other file in the lists of this session has that name, a longer one with it, or one that he
    said as well. at: when he said it."""
    his = set(_words(said))
    mine = [x for x in listed if x.at >= at]
    if mine and not any(x.whole and path in x.paths and set(_words(x.asked)) <= his for x in mine):
        return False                             # it looked for something else, or saw a part
    paths = {p for x in listed for p in x.paths}
    stem = {p: PureWindowsPath(p).stem for p in paths}
    mine = set(_words(stem.get(path)))
    others = [set(_words(s)) for p, s in stem.items() if p != path]
    return _named(stem.get(path, ""), his) and not any(mine <= o or o and o <= his for o in others)


def changed(done: Done) -> bool:
    """Is the thing on the screen another one than the step was shown for?"""
    s = done.step
    if s is None or s.now is None:
        return False
    try:
        return s.now() != s.target
    except Exception:
        log.debug("control mode: couldn't look at the step again", exc_info=True)
        return True


def his_voice(audio) -> str:
    """"yes", "unsure" or "no". No clip, no check, no saved voice: never "yes"."""
    if audio is None or not len(audio):
        return "unsure"
    try:
        from . import control_voice
        got = control_voice.his_voice(audio, len(audio) / RATE)
    except Exception as e:
        log.warning("control mode: his voice couldn't be checked (%s)", type(e).__name__)
        return "unsure"
    return got if got in ("yes", "no") else "unsure"


def whose(audio, stop=None, slow=None) -> str:
    """his_voice on a thread of its own, or "stopped": a "terminate" (stop, an event) ends the wait
    at once, and what the check says after that is lost. slow() is called when it takes a moment."""
    got, over = [], threading.Event()

    def look() -> None:
        try:
            got.append(his_voice(audio))
        finally:
            over.set()
    since = time.monotonic()
    threading.Thread(target=look, daemon=True, name="control-whose").start()
    while not over.wait(0.02) and not (stop is not None and stop.is_set()):
        if slow is not None and time.monotonic() - since >= CHECKING_S:
            say, slow = slow, None
            try:
                say()
            except Exception:
                log.exception("control mode: the box couldn't say that his voice is checked")
    if stop is not None and stop.is_set():
        return "stopped"
    return got[0] if got else "unsure"


class Permit:
    """The step that waits for "allowed": at most one, taken at most once."""

    def __init__(self, clock=time.monotonic):
        self._clock, self._lock = clock, threading.Lock()
        self._has: tuple | None = None           # (what was asked, his order, since when, tries, shown at)
        self._was: tuple | None = None           # put aside by words that may prove to be nobody's

    def put(self, out, words, tries: int = 1, shown: bool = True) -> None:
        """shown: False when its question comes into the box later (showing()): behind a note, or once he
        has finished speaking. Until then nothing he says can be an "allowed" for it."""
        with self._lock:
            now = self._clock()
            self._has, self._was = (out, words, now, tries, now if shown else None), None

    def showing(self) -> None:
        """Its question stands in the box from now on."""
        with self._lock:
            if self._has is not None and self._has[4] is None:
                self._has = (*self._has[:4], self._clock())

    @property
    def shown_at(self) -> float | None:
        h = self._has
        return h[4] if h is not None else None

    @property
    def waits(self) -> bool:
        return self._has is not None

    @property
    def done(self) -> Done | None:
        h = self._has
        return h[0].confirm if h is not None else None

    def left(self) -> float:
        h = self._has
        return max(0.0, WITHIN_S - (self._clock() - h[2])) if h is not None else 0.0

    def drop(self) -> str:
        """It is dead ("terminate", nobody answered). What was not done, or ""."""
        with self._lock:
            h, self._has, self._was = self._has, None, None
        return line_of(h[0].confirm) if h is not None else ""

    def settled(self) -> None:
        """New words are dealt with: what an earlier line put aside is over."""
        self._was = None

    def back(self) -> bool:
        """The words that put it aside were not for Jarvis: it waits on, with its old clock."""
        with self._lock:
            h, self._was = self._was, None
            if h is None or self._has is not None or self._clock() - h[2] > WITHIN_S:
                return False
            self._has = h
            return True

    def answer(self, said, read_at: float = -1e9, stop=None, slow=None) -> tuple[str, object, object, int]:
        """What his words make of it: (verdict, what was asked, his order, tries). It is taken
        out here, so it can never be used twice. Verdicts: "yes", "no", "late", "changed", "early"
        (begun before he could see the question), "stopped", "other", and the ones of `again`.
        stop, slow: see `whose`."""
        with self._lock:
            h, self._has = self._has, None
            self._was = h
        if h is None:
            return "other", None, None, 0
        out, words, at, tries, shown = h
        step, alt = out.confirm.step, getattr(said, "alt", "")
        got = control_line.heard(said, alt, step) if grave(step) else says(str(said), alt, line_of(out.confirm))
        if not grave(step) and only_closes(line_of(out.confirm)) and control_doubt.agrees(said, alt):
            got = "yes"                          # "haan band karo", "yes close it": in the words of the question
        if step is not None and step.easy and not grave(step):
            got = control_meant.agrees(said, alt) or got
            if step.line.startswith(SAVE_FIRST):
                got = {"save": "yes", "lose": "no"}.get(control_save.wish(said), got)
        if control_tier.few() and not grave(step) and got != "yes" and not (
                step is not None and step.line.startswith(SAVE_FIRST)) and control_tier.quick(str(said), alt):
            got = "yes"                          # one hearing that caught the word is enough
        if got == "short":
            got = "voice"                        # one word is never enough to know him by
        when = float(getattr(said, "at", 0.0) or 0.0)
        if got == "yes":
            if self._clock() - at > WITHIN_S:
                got = "late"
            elif getattr(said, "unsure", False) or not getattr(said, "room", True) or \
                    shown is not None and when and shown < read_at and when <= read_at:
                got = "unclear"
            elif shown is None or when and when <= shown:    # the same tick of the clock: he can't have read it
                got = "early"
            elif changed(out.confirm):
                got = "changed"
            elif grave(step):
                got = {"yes": "yes", "no": "not_his", "stopped": "stopped"}.get(
                    whose(getattr(said, "clip", None), stop, slow), "voice")
                if got == "yes" and changed(out.confirm):        # it took a moment
                    got = "changed"
        if got not in ("other", "early"):
            self._was = None
        return got, out, words, tries
