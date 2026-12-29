""""Try again" and "undo that" (owner, message 543): what the last command changed is taken back, and the small agent thinks again.

The agent's own commands: a picture of the PC before and after, and on "try again" a third one; only what the command changed
AND is still as it left it goes back, by code. Instant commands: nothing is recorded for them. What Jarvis noted it did
(memory.recent) goes to the agent, which takes it back with its own tools, through the same gate."""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import replace

from lab.tidy import BLANK, bare, clear

from . import control, stage, whichbrowser
from .agent import allowed_ahead

log = logging.getLogger("jarvis")
RECENT_S = 600.0             # an older command is no "last command" any more
NOTHING = "There's nothing to try again."
CANT = "I can't take that back."
# What he, or Jarvis, reported as gone out or gone for good.
FINAL = re.compile(r"(?:^|[:·])\W*(?:(?:send|sent|post|delete|submit)(?:d|ed|ted)?\b|(?:dis)?like(?=\W*(?:$|['\"]))|(?:dis)?liked (?:this|that|it|the)\b)", re.I)     # not "Liked Songs"
# Only at the start of what he says: "play Try Again" and "press the Try again button" are orders of their own.
TRY = re.compile(
    r"^\W*(?:(?:hey )?jarvis\b\W*)?(?:(?:no|nope|nahi|nahin|arre|ok|okay|नहीं)(?![\w\u0900-\u097f])\W*)*(?:(?:please|can you|could you)\b\W*)?"
    r"(?:try (?:(?:it|that|this) )?(?:once )?again|(?:ek baar )?(?:phir|fir) se (?:(?:try|koshish) kar[a-z]*|kar(?:o| do))|(?:ek baar )?d[ou]bara (?:(?:try|koshish) )?kar[a-z]*(?: do\b)?|"
    r"(?:फिर से|दोबारा|दुबारा) (?:(?:ट्राई|ट्राय|कोशिश) )?कर[\u0900-\u097f]*(?: दो)?)(?![\w\u0900-\u097f])(?!\W*(?:button|link|later)\b)", re.I)
OPENS = ("open_app", "files")          # only after these is a new window the command's own
# "Undo that" alone puts back and stops. "Undo" of something he names (the last sentence) is the agent's.
BACK = re.compile(r"^\W*(?:(?:hey )?jarvis\b\W*)?(?:(?:no|nope|nahi|ok|okay|please)\b\W*)?(?:undo (?:that|it)|take (?:that|it) back|"
                  r"(?:(?:use|usse|ise|isko|usko) )?(?:wapas|vapas) (?:karo|kar do|le lo|lelo)|(?:(?:इसे|उसे|इसको|उसको) )?(?:वापस|वापिस) (?:कर(?:ो| दो)|ले लो)|"
                  r"undo (?:karo|kar do)|अनडू कर(?:ो| दो))(?:\W*please)?\W*$", re.I)


def mine(text: str) -> bool:
    """"try again" or "undo that": the agent's, before any lane. An "undo" that stage or whenends takes today stays theirs."""
    from . import whenends
    return said(text) is not None or bool(BACK.match(text or "")) and not whenends.match(text) and stage.match(text) is None


def said(text: str) -> str | None:
    """What he added to "try again" ("" for nothing), or None: it isn't one."""
    m = TRY.match(text or "")
    return text[m.end():].strip(" ,.!;:-") if m else None


# "वापस करो / कर दो / ले लो" as the English hearing writes them ("Wapus Kero", "Bapas curdo", "Wap is lay low"): by sound.
_V = "[aeiouyhw]*"
SOUNDS_BACK = re.compile(rf"(?:[ei]{{0,2}}t?s+{_V})?[wvb]h?[ao]{_V}[pf]+{_V}s+{_V}(?:(?:k|c(?!h))+{_V}(?:[rl]+(?:[aeiouyhw]+(?:d{_V})?|d{_V})|d{_V})|l{_V}l{_V})")


def alone(text: str) -> str | None:
    """A whole sentence that may come without "Hey Jarvis" right after a command (jarvis.listen_after): the words to
    hand on, or None. "try again later", "don't undo that" and the like are none."""
    text = text or ""
    if re.match(r"\W*undo\W*$", text, re.I) or SOUNDS_BACK.fullmatch(re.sub(r"[\W\d_]", "", text.lower())):
        text = "undo that"
    if BACK.match(text):
        return text
    more = said(text)
    return text if more is not None and re.match(r"$|(?:please$|with\b|i mean)", more.strip(" ?।"), re.I) else None


def within(text: str) -> bool:
    """Is such a sentence anywhere in these words? (jarvis.listen_after: what the PC itself was saying.)"""
    w = (text or "").split()
    return any(alone(" ".join(w[i:j])) for i in range(len(w)) for j in range(i + 1, len(w) + 1))


def _url(u: str) -> str:
    return u if "://" in u else "https://" + u


def _box(desk, ref) -> str | None:
    """What stands in a box he could have typed into; None: no such box."""
    now = desk.live(ref) if ref is not None else None
    return None if now is None or now.password or now.readonly else now.value


def picture(small) -> dict | None:
    """What the PC looks like, as far as a command can change it. None: it couldn't be read, so nothing is put back."""
    try:
        from .media import shared
        from .tools import system_volume
        world, pc = small.world, small.world.pc
        for _ in range(2):                                   # an old list of tabs makes his own tab look like one the command opened
            world._changed()
            s = world.snapshot(2.0)
            if s.tabs_ok and not s.stale:
                break
        else:
            log.info("try again: the tabs couldn't be read in time")
            return None
        tabs = {t.id: replace(t) for t in s.tabs}
        players: dict = {}
        for x in shared().sessions():
            want = "spotify" if "spotify" in x.app.lower() else (x.site or "youtube") if x.browser else x.app
            players[x.app] = (x.playing or players.get(x.app, (False,))[0], want)
        return {"tabs": tabs, "urls": {i: pc.address(t) for i, t in tabs.items() if t.showing},
                "windows": {w.id: (w, control._is_full(w.hwnd), pc.placement(w)) for w in s.windows if w.pid != os.getpid()},
                "front": s.front or next((w.id for w in s.windows if w.front), ""),
                "volume": round(system_volume() * 100), "muted": pc._muted(), "players": players,
                "his": set(world._his_hand)}
    except Exception:
        log.info("try again: the PC couldn't be read", exc_info=True)
        return None


class Redo:
    """The last command, and what it takes to take it back and think again."""

    def __init__(self, small):
        self.small, self.last, self.asked, self.other = small, None, "", ("", "")     # asked: the question open when he said it

    @staticmethod
    def _new(order: str, words: str, tries: list) -> dict:
        return {"order": order, "said": words, "heard": words, "tries": tries, "did": [], "ended": "", "final": [], "typed": []}

    def _last(self) -> dict | None:
        """The agent's own record, or, when something else ran since, what Jarvis noted it did."""
        notes, undone = [n for n in list(self.small.app.memory.recent) if not n["heard"].startswith("Hey Jarvis (")], False
        while notes and (said(notes[-1]["heard"]) is not None or BACK.match(notes[-1]["heard"])):     # those are about the one before
            n = notes.pop()
            undone = bool(BACK.match(n["heard"])) and abs(n["at"] - self.small.nudged) > 3 or undone          # that one only asked whether it was meant
        note, own = notes[-1] if notes else None, self.last
        if not note or own and (note["at"] < own["at"] or note["at"] - own["at"] < 5 and note["heard"] in f'{own["heard"]}\n{own["said"]}'):
            return own
        cur = self._new(allowed_ahead(note["heard"]) or note["heard"], note["heard"], [])      # a yes is never kept
        cur.update(did=[note["did"]], at=note["at"], final=[note["did"]] if FINAL.search(note["did"]) else [], undone=undone)
        if self.other[0] == note["heard"]:
            cur["alt"] = self.other[1]
        return cur

    def start(self, words: str, reply: bool) -> dict:
        """The agent's command, before its first act. An answer goes on with the command that asked."""
        if not (reply and self.last and "before" in self.last):
            prev = self.last
            self._go(allowed_ahead(words) or words, words, [])["prev"] = prev
        return self.last

    def ran(self, cur: dict, words: str, alt: str) -> None:
        """The agent's own account of what it did, and the picture after."""
        small = self.small
        if "prev" in cur and not small.line and not small.did:             # not meant for Jarvis: the one before stays the last
            self.last = cur["prev"]
            return
        cur.setdefault("alt", alt)
        cur["did"] += [f"{s[1]} {s[2]}: {s[3] if len(s) > 3 else ''}"[:200] for s in small.stat.get("steps", [])]
        cur["final"] += small.stat.get("final", [])
        cur["ended"] = small.line or small.asks() or cur["ended"]
        cur.pop("prev", None)
        cur.update(heard=words, after=picture(small), at=time.time())
        if cur.get("before") and cur["after"]:               # also after a command that failed: from now on it is seen whether he uses them
            for i, t in cur["after"]["tabs"].items():
                if i not in cur["before"]["tabs"] and i not in small.world._opened:
                    small.world._opened[i], small.world._for[i] = t.site_name, words
        cur["urls"] = {i: list(u) for i, u in small.tidy.urls.items()}
        cur["typed"] = [(ref, was, _box(small.desk, ref)) for ref, was in small.tidy.typings]

    def _go(self, order: str, words: str, tries: list) -> dict:
        self.last = self._new(order, words, tries)
        self.last.update(before=picture(self.small), at=time.time())
        return self.last

    # ---- "try again" and "undo that"

    def retry(self, words: str) -> tuple[tuple[str, str], str] | None:
        """Puts the last command's changes back. ((his first order, what Claude is told), the line for him), or None: no last command."""
        old = self._last()
        if old is None or time.time() - old["at"] > RECENT_S:
            return None
        back, kept = self._undo(old) if "before" in old else ([], [])
        tries = [*old["tries"], old]
        cur = self._go(old["order"], words, tries)
        cur.update(alt=old.get("alt", ""), final=list(old["final"]))       # said again after a second try: it still stands
        told = ["He says your last try was wrong. Work out what he really meant.",
                f'His order was: "{old["order"]}"' + (f' (or was it: "{old["alt"]}")' if old.get("alt") else "")]
        for n, t in enumerate(tries, 1):
            told.append(f"Try {n}" + (f' (after he said "{t["said"]}")' if n > 1 else "") + f": {'; '.join(t['did'][-8:]) or 'nothing'}. It ended: {t['ended'] or 'no word'}")
        if back or kept or old.get("undone"):
            told.append((" ".join(back) or "Put back already.") + (f" Still as it was left: {', '.join(kept)}." if kept else ""))
        else:
            told.append("Nothing is put back yet: first take back what that did, if it still shows and can be taken back.")
        if old["final"]:
            told.append(f"Done for good, never do it again unless he asks for it now: {'; '.join(old['final'])}.")
        told.append("What he says now is about that order: read both together, and where they differ what he says now wins. Don't take the same "
                    "steps again: take another reading of his words or of the screen. If two readings are equally likely, ask one short question.")
        stands = [f"Already done, not taken back: {'; '.join(old['final'])}."] if old["final"] else []
        return (old["order"], "\n".join(told)), " ".join(stands + ([f"I couldn't put back {', '.join(kept)}."] if kept else []))

    def undo(self, words: str) -> str | tuple[str, str]:
        """"Undo that": the line for him, or, once, (his order, what Claude is told) when no change of it is on record."""
        old = self._last()
        if old is None:
            return "There's nothing to undo."
        if old.get("undone"):
            return "There's nothing more to undo."
        if time.time() - old["at"] > RECENT_S:
            return CANT
        back, kept = self._undo(old) if "before" in old else ([], [])
        if back or kept:
            old.update(undone=True, heard=words, at=time.time())
            told = back + ([f"I couldn't put back {', '.join(kept)}."] if kept else [])
            return " ".join(told + ([f"Already done, not taken back: {'; '.join(old['final'])}."] if old["final"] else []))
        if old["final"] or FINAL.search(old["ended"]):
            return CANT
        self._go(old["order"], words, [])["undone"] = True
        return old["order"], (
            f'He says: take that back, and nothing else. His last command, {int(time.time() - old["at"])} seconds ago: "{old["order"]}". '
            f"Jarvis reported: {'; '.join(old['did'][-8:]) or 'nothing'}. Undo only what that changed, then stop. If it was sent, submitted, liked "
            f"or deleted, he has changed it since, or you can't tell what it changed, do nothing and say only: {CANT} Ctrl+Shift+T reopens only "
            "the tab closed last: check it is the one that command closed, else close it again.")

    def _undo(self, rec: dict) -> tuple[list, list]:
        """(what went back, what couldn't): only what the command changed and is still as it left it."""
        b, a, now = rec.get("before"), rec.get("after"), picture(self.small)
        back, kept = [], []
        if not (b and a and now):
            return [], ["what the last one did"]
        world, desk, pc = self.small.world, self.small.desk, self.small.world.pc
        urls, his = rec["urls"], now["his"]

        def step(done: str, fn) -> None:                  # fn: True went back, False couldn't, None nothing to do
            self.small._halt()                            # "terminate": outside the try, it ends the whole undo
            try:
                if (out := fn()) is not None:
                    (back if out else kept).append(done)
            except Exception:
                log.info("try again: %s failed", done, exc_info=True)
                kept.append(done)

        def act(name: str, *args):
            out = world._act(name, *args)
            return not (isinstance(out, str) and out)        # pc's methods answer with why not

        def same(i: str) -> bool:
            """Is this tab still the page the command left there?"""
            t, was, url, left = now["tabs"][i], a["tabs"][i], now["urls"].get(i), a["urls"].get(i)
            return bare(url) == bare(left) if url and left else t.title == was.title or bool(BLANK.match(was.title or ""))

        # text first: its box may be gone once the page changes
        for ref, was, left in rec["typed"]:
            if was is not None and left is not None and left != was and _box(desk, ref) == left:
                step("the typed text", lambda ref=ref, was=was: self._retype(ref, was))

        # the page it left
        for i, t in now["tabs"].items():
            if i not in b["tabs"] or i in his:
                continue
            was = b["urls"].get(i) or (urls.get(i) or [""])[0]
            left = a["urls"].get(i) or (urls.get(i) or ["", ""])[1]
            if not (was and left) or bare(was) == bare(left):
                continue

            def go_back(t=t, was=was, left=left):
                if not t.showing:
                    pc.show_tab(t)
                if bare(pc.address(t)) != bare(left):        # he has gone on from there
                    return None
                return bool(world._act("send_tab", t, _url(was)))
            step("the page", go_back)

        # tabs it opened
        for i in [i for i in a["tabs"] if i not in b["tabs"] and i in now["tabs"] and i not in his and same(i)]:
            def shut(t=now["tabs"][i]):
                if t.showing and desk.drafts(t.hwnd):        # his own words stand in it
                    return False
                world._closing[t.id] = ""                    # closed by jarvis, not by him
                return bool(world._act("close_quiet", t)) or not world._act("close_tab", t)[0]
            step("a tab it opened", shut)

        # tabs it closed
        lost = [t for i, t in b["tabs"].items() if i not in a["tabs"] and i not in now["tabs"] and all(x.title != t.title for x in now["tabs"].values())]
        for t in lost:
            url = b["urls"].get(t.id) or (urls.get(t.id) or ["", ""])[1]
            newest = len(lost) == 1 and set(a["tabs"]) <= set(now["tabs"])         # else "reopen closed tab" would give back one of his
            if url or newest:
                step("a closed tab", lambda t=t, url=url, newest=newest: act("reopen", t, url and _url(url), newest))
            else:
                kept.append("a closed tab")

        # which tab each window shows
        shown = lambda p: {t.hwnd: i for i, t in p["tabs"].items() if t.showing}
        sb, sa, sn = shown(b), shown(a), shown(now)
        for hwnd, i in sb.items():
            if sa.get(hwnd) != i and sn.get(hwnd) == sa.get(hwnd) and i in now["tabs"] and (sa.get(hwnd) not in now["tabs"] or same(sa[hwnd])):
                step("the tab in front", lambda i=i: act("show_tab", now["tabs"][i]))

        self._windows(rec, b, a, now, step, act)

        if b["volume"] != a["volume"] and now["volume"] == a["volume"]:
            step("the volume", lambda: act("volume", b["volume"], 0, ""))
        if b["muted"] != a["muted"] and now["muted"] == a["muted"]:
            step("mute", lambda: act("mute", b["muted"]))

        # playing, last: closing a tab or going back has stopped some of it already
        cur = picture(self.small)
        for app, (playing, want) in a["players"].items():
            was = b["players"].get(app, (False,))[0]
            if was != playing and cur and cur["players"].get(app, (None,))[0] == playing:
                step("playback", lambda was=was, want=want: act("media", "play" if was else "pause", want, None))
        return ([f"Put back {', '.join(back)}."] if back else []), kept

    def _windows(self, rec: dict, b: dict, a: dict, now: dict, step, act) -> None:
        browser = whichbrowser.exe()                         # the browser's windows come and go with their tabs
        opened = any(d.startswith(OPENS) for d in rec["did"])
        for i, (w, *_) in now["windows"].items():
            if opened and i in a["windows"] and i not in b["windows"] and w.exe != browser and i not in now["his"]:
                if self.small.world.pc.unsaved(w) is False:
                    step("a window it opened", lambda w=w: act("close_window", w))
        for i, (w, *_) in b["windows"].items():
            if i not in a["windows"] and i not in now["windows"] and w.exe != browser:
                step("a window it closed", lambda w=w: act("reopen", w, "", False))
        for i, (w, full, at) in now["windows"].items():
            if i not in a["windows"] or i not in b["windows"]:
                continue
            (_, was_full, was), (_, left_full, left) = b["windows"][i], a["windows"][i]
            if was_full != left_full:                        # a full-screen player is left by its own key, not by size
                if full == left_full:
                    step("full screen", lambda w=w, was_full=was_full: act("bring", w) and act("media", "full_screen" if was_full else "exit_full_screen", "", None))
            elif was != left and at == left:
                step("a window's place", lambda w=w, was=was: act("put_back", w, was))
        front = b["front"]
        if front != a["front"] and now["front"] == a["front"] and front in now["windows"]:
            step("the window in front", lambda: act("bring", now["windows"][front][0]))

    def _retype(self, ref, was: str):
        """The box as it was. Its own value is set; where it has none to set, an empty one is emptied by keys, and his words stay."""
        desk = self.small.desk
        try:
            desk.set_value(ref, was)
        except Exception:
            if was or not clear(desk, ref):
                return False
        time.sleep(.05)
        return (_box(desk, ref) or "").strip() == was.strip()
