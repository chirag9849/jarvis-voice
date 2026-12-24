"""Control mode: what would he lose by this step? One rule for any step, asked right before it acts.

    lost(Step(...)) -> None        nothing of his goes: do it
                    -> Loss        what goes, whether there is a tested way back, and what the box says

No way back: he is asked, with the program's own question quoted, unless his words order that very loss. Nobody can
tell: he is asked too. In a program's own question only the buttons that leave all as it is (Cancel, No, Keep) are
harmless by their name; "OK", "Yes" and "Reload" are what the question makes of them.

The lists here find what is lost. That they find nothing lets a press go only when the question was read, and it asks
nothing. Pure: no Windows, no model, no waiting."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from . import control_save

# What each tool takes away, and the way back that a test proves (tests/test_control_att7_c.py). A tool that isn't
# here has none.
BACK = {
    "type_text": "the old text is held and put back", "rewrite": "the old text is held and put back",
    "fill": "each field gets its old value", "cells": "value and format of each cell are held",
    "timer": "the cancelled ones are set again with their end", "rename_file": "the old name is given back",
    "close": "a page opens again; what was typed on it doesn't come back"}


@dataclass(frozen=True)
class Step:
    tool: str = "click"
    name: str = ""                                   # the button, as he reads it
    dialog: bool = False                             # it stands in a question of a program or of the browser
    texts: Iterable[str] | Callable[[], Iterable[str]] = ()      # what that question says; read only when needed
    unsent: str = ""                                 # text of his that goes with it (typed, not sent)
    changed: str = ""                                # what happened in it since Jarvis opened it, or that it can't be read
    his: tuple[str, ...] = ()                        # his words, all hearings


@dataclass(frozen=True)
class Loss:
    kind: str                                        # replace, discard, format, delete, version, unknown
    what: str                                        # "what is there now is written over"; "" = nobody can tell
    back: str = ""                                   # the tested way back, "" = none
    quote: str = ""                                  # the program's own words
    ordered: bool = False                            # his words order this very loss

    @property
    def asks(self) -> bool:
        return not self.back and not self.ordered

    @property
    def says(self) -> str:
        """For the box, after "Press "OK" in Excel": what is lost, and the program's own words."""
        told = self.what or "I can't tell what it changes"
        return f": {told}" + (f" (\"{self.quote}\")" if self.quote else "")


# (kind, what the program says, what the box says, his words that order it)
_KINDS = tuple((k, re.compile(a, re.I), b, re.compile(c, re.I)) for k, a, b, c in (
    ("discard", r"changes? (?:you(?:'ve| have)? made |that you made )?(?:may|might|will|could) not be saved|unsaved|"
                r"(?:lose|discard|without saving)\b.{0,30}\bchanges|changes.{0,30}\b(?:be )?(?:lost|discarded)|haven't (?:been )?saved",
     "what isn't saved there is lost",
     r"\bdiscard|without saving|n[o'\u2019]?t save|bina save|\blose (?:it|the|my|all)|changes? (?:hata|chho?d)"),
    ("format", r"(?:formatting|formats?|features?|styles?|formulas?|macros?).{0,60}\b(?:lost|lose|removed|not supported|unsupported|discard\w*)|"
               r"(?:lose|contains?).{0,40}\b(?:formatting|features?) ",
     "a part of it is lost in this format", r"plain text is (?:ok|fine)|(?:lose|without|drop) (?:the )?format"),
    ("discard", r"only keeps?|keeps? only|discards?\b.{0,20}\b(?:values?|data)|other values|data (?:loss|will be lost)|will be lost",
     "the other values are lost", r"\bdiscard|keep only|only keep"),
    ("replace", r"\b(?:replac\w*|overwrit\w*|written over|already (?:exists?|contains?|has|data)|already.{0,20}\bdata|same names?)\b",
     "what is there now is replaced", r"\b(?:replac\w*|overwrit\w*|write over|badal\w*)|ki jagah"),
    ("version", r"\b(?:restore|revert)\b.{0,30}\bversions?\b|\brevert\b", "this version takes the place of what is there now",
     r"\b(?:restore|revert)\b"),
    ("reset", r"\b(?:reset|restore (?:the )?defaults?|default settings|start over)\b", "what he had set is lost",
     r"\b(?:reset|defaults?|start over)\b"),
    ("delete", r"\b(?:permanently|can(?:no|')t be (?:undone|recovered|reversed)|erase\w*|wiped?)\b", "it is gone for good",
     r"\b(?:delet\w*|eras\w*|wip\w*|remov\w*|hata\w*|mita\w*)"),
))

# These leave everything as it is, whatever is asked.
_LEAVES = re.compile(
    r"^\W*(?:cancel\w*|no|no,? thanks?|not now|(?:maybe |ask me )?later|back|go back|stay(?: on (?:this )?page)?|skip(?: \w+){0,4}|keep(?: \w+){0,3}|"
    r"don[\u2019']?t (?:replace|overwrite|leave|reload|delete|restore|merge|continue|discard)|continue editing|help|(?:show |more |less |hide )?details|"
    r"learn more|more info(?:rmation)?|compare \w+(?: \w+){0,3}|let me \w+(?: \w+){0,5}|rename|save as|copy|minimi[sz]e|maximi[sz]e|"
    r"nahi|rehne do|\u0930\u0926\u094d\u0926 \u0915\u0930\u0947\u0902|\u0928\u0939\u0940\u0902)\W*$", re.I)
# These say yes to whatever is asked.
_YES = re.compile(
    r"^\W*(?:ok(?:ay)?|yes(?: to all)?|continue|proceed|apply|confirm|accept|reload|leave(?: (?:this |the )?(?:page|site))?|close(?: anyway)?|"
    r"do it|sure|replace.{0,60}|overwrite.{0,40}|merge|restore.{0,40}|revert.{0,30}|haan?|"
    r"\u0920\u0940\u0915(?: \u0939\u0948)?|\u0939\u093e\u0901|\u0939\u093e\u0902)\W*$", re.I)
# On a page, without a question before it: the button does it at once.
_AT_ONCE = re.compile(
    r"^\W*(?:(?:restore|revert)(?: \w+){0,4} (?:version|defaults?|settings)|revert(?: \w+)?|reset(?! (?:zoom|filters?|search|view|sort)\b)(?: \w+){0,4}|"
    r"replace all|start over|discard(?: \w+){0,3}|clear (?:all|everything|formatting|contents?|form))\W*$", re.I)


def _short(texts: Iterable[str], hit: re.Pattern | None) -> str:
    """The sentence of the program that says it, whole, or the first one that asks."""
    texts = [re.sub(r"\s+", " ", str(t)).strip() for t in texts if str(t).strip()]
    one = next((t for t in texts if hit is not None and hit.search(t)), "") or next((t for t in texts if "?" in t), "") or \
        max(texts, key=len, default="")
    asked = next((t for t in texts if t != one and "?" in t and len(one) + len(t) < 160), "") if "?" not in one else ""
    one = f"{one} {asked}".strip()
    return one if len(one) <= 160 else one[:157].rstrip() + "..."


def _of(text: str, his: tuple[str, ...], quote=None) -> Loss | None:
    for kind, says, what, order in _KINDS:
        if says.search(text):
            return Loss(kind, what, "", quote(says) if quote else "", any(order.search(h) for h in his))
    return None


def leaves(name: str) -> bool:
    """In a program's question: does this button leave everything as it is?"""
    return _LEAVES.match(name or "") is not None


def lost(step: Step) -> Loss | None:
    """What he loses by this step. None: nothing."""
    if step.unsent:
        return Loss("discard", "what was typed there isn't sent and would be lost", "", step.unsent[:60],
                    any(_KINDS[0][3].search(h) for h in step.his))
    if step.changed:
        return Loss("discard", step.changed)
    if step.tool == "save":                          # a file is written over by what stands there now
        return Loss("replace", "it writes over the file, and you didn't say save", ordered={
            w for w in map(control_save.wish, step.his) if w} == {"save"})
    if step.tool not in ("click", "press_keys"):
        return None if step.tool in BACK else Loss("unknown", "")
    name = re.sub(r"[&\u200b]", "", step.name or "").strip()
    if _LEAVES.match(name):
        return None
    if not step.dialog:
        if not _AT_ONCE.match(name):
            return None
        return _of(name, step.his) or Loss("discard", "what is there now is lost", "", "", any(
            name.lower() in h.lower() for h in step.his))
    texts = [str(t) for t in (step.texts() if callable(step.texts) else step.texts)]
    if name and not _YES.match(name):                # its own name says what it does: the other rules judge it
        from .control_gate import readable
        dark = [t for t in texts if "?" in t and not readable(t)]      # ... unless nobody here reads this language
        return _of(name, step.his) or (Loss("unknown", "", "", _short(dark, None)) if dark and not readable(name) else None)
    said = [t for t in texts if t.strip() and t.strip().lower() != name.lower()]
    got = _of(" \n ".join(said), step.his, lambda hit: _short(said, hit))
    if got is not None:
        return got
    asked = [t for t in said if "?" in t]
    if asked or not said:                            # it asks something that nobody here knows, or can't be read
        words = set(re.findall(r"[a-z]{4,}", " ".join(asked).lower())) - {"want", "this", "that", "with", "your", "sure", "would", "like", "does"}
        return Loss("unknown", "", "", _short(asked, None), bool(asked) and any(
            len(words & set(re.findall(r"[a-z]{4,}", h.lower()))) >= 1 for h in step.his))
    return None
