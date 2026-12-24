"""Control mode asks an AI chat (Claude, ChatGPT, ...) in the tab that is open for it, and sends it (owner, 23 Dec
2026: "Why not just search it in Claude? Like that's obvious", "it keeps opening it in new tabs ... maybe go to a new
chat there", "it didn't send enter").

Until then `ai_ask` opened a new tab with the question in its address every time, and nobody looked whether it went out.

Asks.ask, in this order: which AI (the one he names, else the one in front, else the one he used last, else his
default); which tab of it (in front, else the one he was in last); the chat that is open there, or a new one in the
same tab; the question typed in its box, Enter, and a look whether the box is empty again. A tab that holds something
he typed and didn't send, and a Claude Code session, are left as they are.
"""
from __future__ import annotations

import logging
import re

from .control_hands import EDIT, El, Job, Stopped
from .control_parts import Done, Own
from .control_world import Tab

log = logging.getLogger("jarvis")

NEW = {"claude": "https://claude.ai/new", "chatgpt": "https://chatgpt.com/", "perplexity": "https://www.perplexity.ai/",
       "gemini": "https://gemini.google.com/app"}
APPS = {"claude.exe": "claude", "chatgpt.exe": "chatgpt"}          # their own programs, beside the pages
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "perplexity": "Perplexity", "gemini": "Gemini"}
_WORDS = {"claude": "claude", "claude ai": "claude", "claude.ai": "claude", "anthropic": "claude", "chatgpt": "chatgpt", "chat gpt": "chatgpt",
          "gpt": "chatgpt", "openai": "chatgpt", "chatgpt.com": "chatgpt", "perplexity": "perplexity", "perplexity.ai": "perplexity",
          "gemini": "gemini", "google gemini": "gemini"}
SPEC = {
    "name": "ai_ask",
    "description": "Ask an AI chat (Claude, ChatGPT, Perplexity, Gemini) and send it: in the tab of it that is open, or a new one if "
                   "there is none. For every question or search meant for it, also one that names no place while he is in that chat "
                   "or just had it opened (\"open Claude and search for ...\"). app: the one he names; leave it out for the one he is "
                   "in. chat: \"same\" when it goes on with what that chat is about, else \"new\".",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["prompt"], "properties": {
        "prompt": {"type": "string"}, "app": {"type": "string"}, "chat": {"type": "string", "enum": ["same", "new"]}}}}
_FRESH = re.compile(r"^(?:(?:new (?:session|chat|conversation)|home)\s*[-|\u2013]\s*)?(?:claude|chatgpt|perplexity|(?:google )?gemini)$", re.I)
_NOT_A_CHAT = re.compile(r"^(?:https?://)?(?:www\.)?claude\.ai/(?:code|artifacts?|design|settings|cowork|customize|admin|login)\b", re.I)
READY_S = 8.0          # a chat page shows its box
SENT_S = 2.5           # the box is empty after Enter
POLL_S = 0.1


def which(name: str) -> str:
    """The AI chat of that name ("my Claude", "claude.ai"), "" for anything else."""
    key = " ".join(str(name or "").lower().split())
    key = re.sub(r"^(?:https?://)?(?:www\.)?|^(?:my|the) |(?: (?:tab|chat|website|site|page))+$|/(?:new)?$", "", key).strip()
    return _WORDS.get(key, "")


def is_fresh(title: str) -> bool:
    """A page of an AI chat on which nothing was asked yet."""
    return _FRESH.match(" ".join(str(title or "").split())) is not None


def app_of(w) -> str:
    """The AI whose own program this window is, or ""."""
    return APPS.get(str(getattr(w, "exe", "") or "").lower(), "")


def in_app(ai: str, id_: str) -> str:
    """How to ask in the program: its box is typed into like any other, and no tab is opened beside it."""
    return (f"the {NAMES[ai]} app ({id_}): what is meant for it is typed into its own box there, type_text with enter true "
            "(a new question: its new chat first), never ai_ask.")


def line_for(s) -> str:
    """For the list of what is open: he is in an AI chat, so that is where a question goes."""
    if ai := app_of(s.get(s.front)):
        return "He is in " + in_app(ai, s.front)
    t = s.get(s.showing)
    if not isinstance(t, Tab) or t.site not in NEW:
        return ""
    return (f"He is in {NAMES[t.site]} ({t.id}): \"search ...\", \"ask ...\" or a question to look up, with no other place named, "
            "is for it: ai_ask.")


class Asks:
    def __init__(self, world, hands):
        self.world, self.h = world, hands

    # ---- which tab

    def _which(self, s, app: str) -> str:
        """The AI that he means."""
        if app and (hit := which(app)):
            return hit
        if hit := app_of(s.get(s.front)):
            return hit
        t = s.get(s.showing)
        if isinstance(t, Tab) and t.site in NEW:
            return t.site
        last = next((ai for x in self.world.lately_in() if (ai := self._ai(x))), "")
        if last:
            return last
        from . import defaults
        got = which(defaults.get("ai", getattr(self.world.pc, "cfg", None)))
        return got or "chatgpt"

    @staticmethod
    def _ai(x) -> str:
        """The AI that this tab or window is, or ""."""
        return (x.site if x.site in NEW else "") if isinstance(x, Tab) else app_of(x)

    def _app(self, s, ai: str) -> str:
        """The window of its own program, when he means that one: it is in front, or he was in it later than in a tab of
        that AI, or there is no such tab."""
        front = s.get(s.front)
        if app_of(front) == ai:
            return front.id
        shown = s.get(s.showing)
        if isinstance(shown, Tab) and shown.site == ai:
            return ""
        x = next((x for x in self.world.lately_in() if self._ai(x) == ai), None)
        if x is not None:
            return "" if isinstance(x, Tab) else x.id
        return "" if any(t.site == ai for t in s.tabs) else next((w.id for w in s.windows if app_of(w) == ai), "")

    def _tab(self, s, ai: str):
        """Its tab: in front, else the one he was in last, else the one that stands furthest to the right."""
        mine = [t for t in s.tabs if t.site == ai]
        if not mine:
            return None
        order = [x.id for x in self.world.lately_in()]
        return next((t for t in mine if t.id == s.showing), None) or min(
            mine, key=lambda t: (order.index(t.id) if t.id in order else len(order), -t.place))

    # ---- the ask

    def ask(self, prompt: str, app: str = "", chat: str = "", said="", cancel=None) -> Done:
        self.h._ready_thread()
        try:
            return self._ask(prompt, app, chat, said, cancel)
        except Stopped as e:
            return Done(False, Own(str(e) or "Stopped."))

    def _ask(self, prompt: str, app: str, chat: str, said, cancel) -> Done:
        prompt = "\n".join(" ".join(line.split()) for line in str(prompt or "").strip().splitlines()).strip()
        if not prompt:
            return Done(False, Own("Ask it what? No words were given."))
        s = self.world.snapshot()
        ai = self._which(s, app)
        if own := self._app(s, ai):              # his chat stands in the program: a tab would be another chat
            return Done(False, Own(f"Nothing was asked yet. He uses {in_app(ai, own)}"))
        name, t, opened = NAMES[ai], self._tab(s, ai), []
        job = Job(said, cancel)
        here = t is not None and t.id == s.showing
        go_on = chat == "same" or here and chat != "new" and is_fresh(t.title)
        if t is not None:
            if not here:
                got = self.world.run("switch", {"id": t.id}, said, cancel)
                if not got.ok:
                    return got
            if _NOT_A_CHAT.match(self.world.pc.address(t) or "") or not go_on and not is_fresh(t.title) and self.world._holds(t):
                t = None                         # his Claude Code, or words of his that aren't sent: another tab
            elif not go_on and not is_fresh(t.title):
                was = t.title
                if self.world.send_tab(t, NEW[ai]):
                    self._turned(job, t.id, was)
                else:
                    t = None
        if t is None:
            got = self.world.run("open", {"items": [{"kind": "address", "name": NEW[ai], "new": True}]}, said, cancel)
            if not got.ok:
                return got
            opened = list(got.opened)
            t = self.world.snapshot().get((got.changed or opened or [""])[0])
        at = t.id if t is not None else ""
        box = self._box(job)
        if box is None:
            return Done(False, Own(f"{name} is in front, but its box didn't show in time, so nothing was asked. Look at the page, then type it in."),
                        changed=[at] if at else [], opened=opened)
        job.els["ask"], job.keys = box, True
        done = self.h._run("type_text", {"id": "ask", "text": prompt, "mode": "replace", "enter": True}, job)
        done.changed, done.opened = [i for i in dict.fromkeys([at, *done.changed]) if i], opened
        if not done.ok:
            return done
        if not self._sent(job, box, prompt):
            done.ok, done.undo = False, None
            done.text = Own(f"It stands in {name}'s box, but it isn't sent: press its Send button.")
            return done
        done.text, done.undo = Own(f"Asked {name} in {at or 'its tab'}, and sent."), None
        return done

    def _turned(self, job: Job, id_: str, was: str) -> None:
        """The old chat is gone from the tab: only then may anything be typed there."""
        until = self.h.clock() + READY_S
        while self.h.clock() < until:
            self.h._check_stop(job)
            t = self.world.snapshot().get(id_)
            if t is not None and t.title != was:
                return
            self.h.sleep(POLL_S)
        raise Stopped("The new chat didn't open, so nothing was typed.")

    def _box(self, job: Job) -> El | None:
        """Where a question is typed: the box with the cursor, else the only one there is; the lowest of several."""
        until, d = self.h.clock() + READY_S, self.h.desk
        while True:
            self.h._check_stop(job)
            hwnd = int(d.foreground() or 0)
            p = self.h._place(hwnd) if hwnd and not d.is_shell(hwnd) else None
            if p is not None and p.host:
                found = []
                focus = d.focused_ref()
                for ref, name, role in [(focus, "", "")] * (focus is not None) + list(d.controls(hwnd, *EDIT)):
                    now = d.live(ref)
                    if now is None or now.password or not now.enabled or now.role not in EDIT:
                        continue
                    el = El("ask", ref, hwnd, now.name, now.role)
                    if self.h._box(el, now, p)[0] == "ai":
                        if ref is focus:
                            return el
                        found.append((now.rect[1], el))
                if found:
                    return max(found, key=lambda x: x[0])[1]
            if self.h.clock() >= until:
                return None
            self.h.sleep(POLL_S)

    def _sent(self, job: Job, box: El, prompt: str) -> bool:
        """The box is empty again, or gone with its page. One that can't be read counts as sent."""
        until, words = self.h.clock() + SENT_S, " ".join(prompt.split())[:40]
        while True:
            now = self.h.desk.live(box.ref)
            if now is None or now.value is None or words not in " ".join(str(now.value).split()):
                return True
            if self.h.clock() >= until:
                return False
            self.h._check_stop(job)
            self.h.sleep(POLL_S)
