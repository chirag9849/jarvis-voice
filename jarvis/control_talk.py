"""Control mode's conversation on the real app (design note). control_live starts one Talk
per session when [control_mode] conversation is true; app._decide_and_act hands it every
request of the session first. handle() -> False means today's path does it (Claude is down,
a password, "shut down", an answer to a feature's own question).

1. for_jarvis: the one local decision whether words may be for Jarvis. It drops only what is
   plainly talk between people or no request; Claude decides about the rest (not_for_me).
2. local: what today's instant lanes are certain of (volume, pause, "open Spotify", a timer).
   Words that need the conversation ("the first one", "close it", "again") never go there, and
   anything a lane couldn't do goes to Claude with his words, never to a dead end.
3. Claude (jarvis/control_brain.py), with the parts' tools and Old's.

Privacy: the log gets the kind of a result and its length, never an answer's text; words
that weren't for Jarvis are kept nowhere.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import replace
from typing import Any

from . import control_allow as allow, control_brain as cb, control_local, control_mode as cm, \
    control_gate as gate, control_doubt, control_meant as meant, control_save, control_tier, control_words, whenends
from .control_parts import Done, Own, Said, Step

log = logging.getLogger("jarvis")

RECENT_S = 120.0             # so soon after a request short words may go on from it
MEDIA_DO = frozenset("play pause next previous mute unmute".split())
_CLOCK = re.compile(r"^(?:what(?:'s| is) the time|what time is it(?: now)?|(?:abhi )?(?:time kya|kya time|kitne baje|kitna baja|samay kya)\b.{0,14})$")
_NOTE = re.compile(r"^(?:please )?(?:note(?: down)?(?: that)?|(?:make|take) a note(?: that| of)?)[:,]? (.+)$", re.I | re.S)
_WRITES_NOW = re.compile(r"\b(?:note\w*|word|write|type|likh\w*|dictate|document|excel|sheet)\b", re.I)
_PLAYS_NOW = re.compile(r"\b(?:play\w*|song|songs|music|video|gaan\w*|gan[ae]|chala\w*|laga\w*|baja\w*|pause|resume|next|spotify|youtube|netflix)\b", re.I)
BESIDE = frozenset("say not_for_me wait_for_rest volume timer note add_task find_files leave_control_mode".split())   # touch no window

# ---- 1. may these words be for Jarvis? --------------------------------------------------------

_FILL = frozenset("""yes yeah yep no nope ok okay hmm hm um uh ah oh acha accha haan han hello hi
hey thanks thank bye sorry please so and but well right wow nice good great true really what
huh sure cool alright theek nahi arre yaar wait""".split())
_PEOPLE = re.compile(r"^(?:(?:and|so|but|then|well|because|no|yes|yeah|oh|acha|arre) )*"
                     r"(?:he|she|they|we|he's|she's|they're|we're|we'll|he'll|she'll|they'll|his|her|"
                     r"their|our|mummy|papa|mom|dad|bhaiya|didi|beta|everyone|somebody|someone)\b")
_WISH = re.compile(r"^(?:and |so |but |no |now )*(?:i (?:want|need|would like|wanna|mean|meant|said|"
                   r"can't (?:see|find|read|hear)|cannot (?:see|find|read|hear)|"
                   r"don't (?:see|understand|want|need)|didn't (?:mean|ask|want))|i'd like|let me|"
                   r"let's|mujhe)\b")
_SAYS = re.compile(r"^(?:(?:and|so|but|then|well|because|oh) )*(?:i|i'm|i'll|i've|i'd|you|you're|"
                   r"you'll|you've|it|it's|that|that's|this|there|there's|my|your|"
                   r"the \w+(?: \w+)?(?= (?:is|was|are|were|has|had|will|can't|won't|didn't|doesn't)\b))\b")
_WORK = frozenset("""explain describe define translate tell summarise summarize shorten rewrite
rephrase fix correct make tick untick fill compare sort filter pick choose get bring copy paste
cut undo redo reopen arrange split snap drag drop rename number count calculate convert list
name jump rewind keep try use highlight mark dismiss accept reply answer look give show put
hide zoom enlarge collapse expand organise organize clear reset save export print share attach
insert replace swap order buy delete stop continue go come enter submit log sign start run
help check watch listen read play open close do""".split())
_ASKING = frozenset("""what what's whats which who who's whose when where where's why how how's is
are was were does do did can could will would should has have any""".split())
_HERE = re.compile(r"\b(?:this|here|these|page|screen|error|button|link|results?|price|total|"
                   r"paragraph|list|table|cell|row|column|text|word|article|email|chat|message|"
                   r"review|download|selected|tab|window|volume|sound|brightness|timer|weather)\b")


def for_jarvis(text: str, recent: bool = False, judge=None, names=()) -> bool:
    """May these words be for Jarvis? recent: he was working with Jarvis just now. Then only
    Claude can tell ("her office is where" is about the mail he has open), and nothing but
    empty words is dropped here. Long after that, what is plainly said between people is
    dropped, unless it asks for something by a name that is open. names: the words of the
    titles that are open."""
    from . import brain, split
    from .control_live import _MEDIA, _ON_PC, _to_people
    words = cm.after_name(text)
    t = cm.plain(words)
    w = t.split()
    if not w:
        return False
    if judge is not None and judge(words) is not None:
        return True
    if all(x in _FILL for x in w):
        return False
    if recent:
        return True
    lead = split._LEAD.sub("", t).split() or w
    asks = lead[0] in _ASKING or lead[0] in split.VERBS or lead[0] in _WORK
    if asks and names and any(x in names for x in lead[1:]):
        return True
    if len(w) == 1 or brain.talks_to_others(words) or _to_people(words) or _PEOPLE.match(t):
        return False
    on_pc = bool(_ON_PC.search(t) or _MEDIA.search(t) or _HERE.search(t))
    if _WISH.match(t):
        return on_pc
    if _SAYS.match(t):
        return False
    if lead[0] in _ASKING:
        return on_pc
    return asks or on_pc or split._HINDI_END.search(words) is not None


# So long after a request a short line that nobody here can place still goes to Claude, which may say
# that it isn't for it. Later he is only shown what was heard.
MAYBE_S, MAYBE_WORDS, AGAIN_S = 600.0, 8, 60.0
# He tells somebody about himself or about them ("I'm so tired"). "It's too loud" may be an order.
_OF_HIM = re.compile(r"^(?:(?:and|so|but|then|well|because|oh) )*(?:i|i'm|i'll|i've|i'd|you|you're|you'll|"
                     r"you've|my|your)\b")
_APPS = frozenset("""whatsapp gmail youtube spotify netflix outlook word excel powerpoint notepad calculator brave
chrome paint settings calendar maps amazon flipkart telegram instagram linkedin""".split())


def short_and_unclear(text: str, names=()) -> bool:
    """A short line that is neither plainly for Jarvis nor plainly between people ("any new emails",
    "archive it"). A long one that names nobody stays out: talk in the room and videos are no orders."""
    from . import brain
    from .control_live import _ON_PC, _to_people
    words = cm.after_name(text)
    t = cm.plain(words)
    w = t.split()
    if not w or len(w) > MAYBE_WORDS or all(x in _FILL for x in w):
        return False
    if len(w) == 1:
        return w[0] in _APPS or w[0] in names
    if brain.talks_to_others(words) or _to_people(words) or _PEOPLE.match(t):
        return False
    return not _OF_HIM.match(t) or bool(_ON_PC.search(t) or _HERE.search(t))


# Words of a title that say nothing about which one it is.
_DULL = frozenset("""with your from this that what when where have here there they them will about
home page site more just like than then into over some food water door open close""".split())


# ---- 2. what a local lane is certain of -------------------------------------------------------

# Words that only mean something with what was said, shown or opened before.
_POINTS = re.compile(
    r"\b(?:it|its|that|this|these|those|them|they|both|all|again|same|other|another|one|ones|"
    r"first|second|third|fourth|fifth|last|next|previous|before|earlier|back|also|instead|too|but|"
    r"not|no|like|more|less|new|tabs?|windows?|everything|rest|left|right|usual|"
    r"doosra|dusra|pehla|wahi|woh|yeh|isko|usko)\b", re.I)
_POINTS_PLAYER = re.compile(r"\b(?:again|same|other|another|ones?|those|both|instead|but|like|tabs?|"
                            r"windows?|first|second|third|fourth|last time|also|not)\b", re.I)
# Fixed phrases of the feature modules that Claude does better with what is open and what was
# said: they had no idea of "the first one" and ended at "I couldn't find that tab".
TO_CLAUDE = frozenset("""tab_switch close_thing summarize ask_page find_file labels recall memory_about
type_text press_key scroll new_tab like later continue_watching clipboard_back handy
save_pdf
move_file
half_windows
move_windows rewrite_selected what_is_this""".split())     # 2026-12-25: "undo that" there is about its own
# last step, and it looks and rewrites by itself
# The habit lanes may do these for words that name the thing itself.
HABITS = frozenset("""open_app open_place volume media spotify_play netflix_open youtube_play
theme""".split())
OPENS = frozenset("open_app open_place netflix_open whatsapp_open streaming".split())
# "Open a new tab" and nothing else, in our letters ("नए tab में जाओ" is "nae tab men jao"): the one plain window order
# he gave three times and more that always went through Claude, 1.5 to 2.8 s (25 Dec 2026). "The new tab" is one that is
# there already, "a new tab of YouTube" has a page to it: Claude.
_NEW_TAB = re.compile(
    r"^(?:(?:please|now|okay|ok) )?(?:(?:open|start|make|create|(?P<go>go to)) (?:(?:up )?an? )?(?:new|fresh|empty|blank) tab|"
    r"(?:ek )?(?:new|na(?:y|e|i)\w*) tab (?:(?P<ja>me|mein|men|main) ja(?:o|iye)|(?:khol\w*|bana\w*)(?: (?:do|de|karo))?))"
    r"(?: (?:in|on) (?:the |my )?(?P<where>[a-z ]+?))?(?: please)?$")
# "Open / switch to / go to / full screen / close <app>" and nothing else (25 Dec 2026: 5 to 24 s each through Claude).
_APP_ORDER = re.compile(r"^(?:(?:please|now|okay|ok) )?(?P<do>open|switch to|go to|full ?screen|close) "
                        r"(?:(?:the|my) )?(?P<app>.+?)(?: please)?$")
BY_WORLD = frozenset({"switch", "close", "arrange"})   # the instant lane does these with Claude's tools and checks
_MORE = re.compile(r"^(?:(?:show |read )?(?:me )?more|go on|carry on|continue|keep going|read on|"
                   r"(?:the )?next page|aur(?: dikhao)?)$")
_FAILED = re.compile(r"^(?:sorry\b|i (?:couldn'?t|can'?t|could not|cannot|didn'?t|don'?t|wasn'?t)\b|"
                     r"(?:couldn'?t|can'?t|could not|cannot) |no (?:such |open )?\w+|nothing |"
                     r"there(?:'s| is| are) no\b|not found|.{0,40}\b(?:isn'?t|aren'?t|wasn'?t) "
                     r"(?:open|there|playing|running|found)\b)", re.I)


# "Leave it" is for the window a routine asked about; with one of these the routine ends too.
_STAYS = frozenset("leave let keep stay open be as is alone it that this one there close send do rehne rakho rakh khula chhod chod chodo de please "
                   "haan not now mat karo kar band isko usko".split())
_ENDS_ALL = frozenset("terminate stop cancel abort ruk ruko bas band wait hold enough end quit".split())


def failed(result) -> bool:
    """Does an old action's result say that it wasn't done? They answer in plain words, and
    "I couldn't find that tab" was logged as done (his trial, 22 Dec 2026)."""
    from .tools import Failed
    return isinstance(result, Failed) or isinstance(result, str) and \
        _FAILED.match(result.strip()) is not None


def _same(word: str, names) -> bool:
    """Is this program's or site's name one of these, spaces and case aside?"""
    from . import wincontrol
    got = wincontrol._squash(word or "")
    return bool(got) and got in {wincontrol._squash(n) for n in names}


def _windows_of(s, names) -> list:
    """The open windows of that program, by its name or its .exe."""
    return [w for w in s.windows if _same(w.app, names) or _same(w.exe.removesuffix(".exe"), names)]


# ---- today's actions as a part ------------------------------------------------------------------

ALWAYS = """whatsapp_open next_episode app_control remember forget_rule audio_output wifi_connect
theme dictate screen_task ai_ask email_draft set_default add_task start_second_brain
stop_second_brain second_brain_ask second_brain_do second_brain_control relay_control""".split()
WITHOUT_WORLD = """open_app open_place web_search youtube_search youtube_play netflix_open
spotify_play spotify_resume media volume window window_ctl browser keys""".split()


# The older actions that answer only with a sentence of ours round his own words ("Connected to
# Home."). What any other one brings back is somebody else's words (control_brain._from).
OURS = frozenset("""app_control remember forget_rule audio_output wifi_connect theme dictate email_draft
set_default add_task start_second_brain stop_second_brain second_brain_ask second_brain_control
whatsapp_open open_app open_place web_search youtube_search youtube_play netflix_open spotify_play
spotify_resume media volume window window_ctl keys""".split())


def report_length(app) -> bool:
    """The screen agent's report for the command log: what it did, and only how long its answer
    is. True: the screen agent worked."""
    rep = getattr(getattr(app, "tools", None), "agent_report", None)
    if not isinstance(rep, dict):
        return False
    if isinstance(rep.get("message"), str):
        app.tools.agent_report = dict(rep, message=f"[{len(rep['message'])} characters]")
    return True


class Old:
    """Today's actions that no part covers, as tools: the same plans, checks and questions."""
    _here = threading.local()                    # .seen: did this step bring words of the screen? .heard: his words
    chats = None                                 # control_chat.Chats, when there are hands

    def __init__(self, app, taken=(), world=None, hands=None):
        self.app, self.entry, self.meta, self.world = app, {}, {}, world
        self.ai = None                               # control_ask.Asks, where the pages can be used
        if hands is not None and world is not None:
            from .control_ask import Asks
            self.ai = world.asks = Asks(world, hands)
        if hands is not None:
            from .control_chat import Chats
            self.chats = Chats(hands)
        self.asks = None                         # the tools.Question of a routine whose other steps wait for his answer
        from .cloud_brain import claude_tools
        names = [*ALWAYS, *(() if "open" in taken else WITHOUT_WORLD)]
        self._specs = [{"name": t["name"], "description": t["description"],
                        "input_schema": t["input_schema"]}
                       for t in claude_tools() if t["name"] in names and t["name"] not in taken]
        for t in self._specs if self.chats is not None else ():
            if t["name"] == "whatsapp_open":
                t["description"] += (" To open a chat, a group's too, call this once with its name as he said it, "
                                     "not a search and clicks.")
        for t in self._specs if self.ai is not None else ():
            if t["name"] == "ai_ask":
                from .control_ask import SPEC
                t.update(SPEC)
        self._specs.append({
            "name": "feature",
            "description": "One of Jarvis's built-in features, by its exact command: \"brief me\", "
                           "\"start a routine\", \"take a screenshot\", \"set brightness to 40\", "
                           "\"what song is this\", \"lock the PC\", \"join my meeting\", \"my day\". "
                           "Only when no other tool does it.",
            "input_schema": {"type": "object", "properties": {"command": {"type": "string"}},
                             "required": ["command"]}})

    def specs(self) -> list[dict]:
        return self._specs

    def label(self, name: str, args: dict) -> str:
        return "Working on the screen" if name == "screen_task" else ""

    def _run(self, name: str, args: dict, said: str, cancel) -> Done:
        from .tools import ToolError
        app, self._here.seen = self.app, False
        words = str(getattr(said, "request", "") or said)
        app.tools.heard = words
        app.tools.screen_allowed = not getattr(said, "unsure", False)
        app.tools.agent_report = None
        app.tools.chat_by_name = self._open_chat if self.chats is not None else None
        self._here.heard, self._here.cancel = (words, str(getattr(said, "alt", "") or "")), cancel
        try:
            if name == "feature":
                from . import extras, routineclock
                from .agent import hard_request
                if hard_request(args["command"]):        # the command it is about to give
                    return Done(False, Own("The features don't do that one. Use the tool for it, or do "
                                           "it on the screen."))
                hit = extras.match(args["command"]) or extras.asks(args["command"]) \
                    if app._extras_on() else None
                if hit is None or hit[0] == "password":
                    return Done(False, Own("There is no such feature."))
                name, args = hit
                # Claude gave "run work setup" for "kindly run work setup at 9": its time was lost.
                if later := routineclock.claude_ran_now(hit, words, self._here.heard[1]):
                    return Done(False, Own(later[1]["say"]))
                weighed = gate.tool(name, args, feature=True)
                if isinstance(weighed, gate.Use):
                    return Done(False, Own(f"The features don't do that one here. Use the tool {weighed.tool} for it."))
                args = self._allowed_all(name, args, said)
                if weighed is not None:              # control_gate.TOOLS: it waits for his yes
                    line = str(app._plan_for(name, dict(args)).label or name)
                    return Done(False, Own("He has to allow it first."), ask=line, step=self._step(line),
                                go=lambda cancel=None: self._start(name, args, words, cancel))
            return self._start(name, args, words, cancel)
        except ToolError as e:
            return Done(False, str(e))

    @staticmethod
    def _allowed_all(name: str, args: dict, said) -> dict:
        """"Movie time, allowed": his yes for the steps of the routine that he names himself."""
        if name != "routine" or args.get("op") != "run" or not getattr(said, "allowed", False) or \
                getattr(said, "unsure", False) or not getattr(said, "room", True):
            return args
        want = set(re.findall(r"\w+", str(args.get("name") or "").lower()))
        return dict(args, pre_allowed=True) if want and want <= set(re.findall(r"\w+", str(said).lower())) else args

    def _start(self, name: str, args: dict, words: str, cancel) -> Done:
        from .tools import ToolError
        app = self.app
        try:
            plan = app._plan_for(name, dict(args))
        except ToolError as e:
            return Done(False, str(e))
        if plan.ask:
            return Done(False, plan.ask, ask=plan.ask, need="choice")
        if plan.shutdown:
            return Done(False, Own("Jarvis itself is only turned off when he says \"shut down\"."))
        if name == "screen_task":
            app._before_screen_task(args, self.entry)
        if cancel is not None and cancel.is_set():
            return Done(False, Own("Stopped."))
        return self._result(app._run_plan(plan, words, hide=False), plan.label, words, cancel)

    def _open_chat(self, name: str, show, number=None):
        """tools._whatsapp_open's way to a chat in control mode. The names it tells were read on the screen."""
        self._here.seen, mine = True, getattr(self._here, "cancel", None)

        def stop() -> bool:
            return any(c is not None and (c.is_set() if hasattr(c, "is_set") else bool(c()))
                       for c in (mine, self.app.tools.cancel))
        return self.chats.open(name, show, heard=getattr(self._here, "heard", ()), number=number, cancel=stop)

    def run(self, name: str, args: dict, said: str, cancel) -> Done:
        if name == "ai_ask" and self.ai is not None:
            return self.ai.ask(args.get("prompt"), str(args.get("app") or ""), str(args.get("chat") or ""), said, cancel)
        done = self._run(name, args, said, cancel)
        if name in OURS and not self._here.seen and not isinstance(done.text, Own):
            done.text = Own(done.text)
        return done

    def _took_report(self) -> None:
        self._here.seen = report_length(self.app) or getattr(self._here, "seen", False)
        self.app._take_agent_report(self.entry)

    def _resume(self, c, label: str, words: str, cancel=None) -> Done:
        """An older step that he allowed: not begun after "terminate", and it gets the stop signal
        when it does more than one thing. (The screen agent looks at the app's own.)"""
        if cancel is not None and cancel.is_set():
            return Done(False, f"Stopped. Not done: {label}.")
        self._here.heard, self._here.cancel = (words,), cancel
        got = c.resume(cancel) if cb._takes_cancel(c.resume) else c.resume()
        if cancel is not None and cancel.is_set():       # it may be done, or a part of it
            return Done(False, f"Stopped. {got}" if isinstance(got, str) and got else "Stopped.", unsure=True)
        return self._result(got, label, words, cancel)

    def _result(self, got, label: str, words: str, cancel=None) -> Done:
        from .tools import Confirm, Plan, Question
        app = self.app
        self._took_report()
        for _ in range(60 if control_tier.few() else 4):     # a form has a question of the older agent for each box
            # A task is easy to take back (full access, kind A), whatever its title says.
            task = isinstance(got, Confirm) and got.kind == "task" and not (self.meta or {}).get("unsure")
            goes = isinstance(got, Confirm) and not (self.meta or {}).get("unsure") and \
                control_tier.old_goes(got.kind, got.question, words)
            if not task and not goes and not (isinstance(got, Confirm) and not self._step(got.question).money and
                                              app._control_gives(words, got, self.entry, self.meta)):
                break
            if cancel is not None and cancel.is_set():
                return Done(False, f"Stopped. Not done: {got.question.rstrip('?')}.")
            c = got
            got = app._run_plan(Plan(c.question.rstrip("?"), lambda: c.resume(cancel)
                                     if cb._takes_cancel(c.resume) else c.resume()), words, hide=False)
            self._took_report()
        if isinstance(got, Confirm):
            c = got
            return Done(False, Own("He has to allow it first."), ask=c.question,
                        step=self._step(c.question),
                        go=lambda cancel=None: self._resume(c, c.question.rstrip("?"), words, cancel))
        if isinstance(got, Question):
            self.asks = got if got.rest else None
            if got.go is not None:
                go = got.go if got.step is None else lambda cancel=None: self._resume(
                    replace(got.step, resume=got.go), got.text.rstrip("?"), words, cancel)
                return Done(False, Own("He has to allow it first."), ask=got.text, step=self._step(got.text), go=go)
            return Done(False, got.text, ask=got.text, need="choice")
        if cancel is not None and cancel.is_set():
            return Done(False, f"Stopped. {got}" if isinstance(got, str) and got else "Stopped.", unsure=True)
        if app._screen_failed(self.entry):       # some of its steps were taken
            return Done(False, str(got or "It didn't get there."), unsure=True)
        if failed(got):
            return Done(False, str(got or "It didn't get there."))
        return Done(True, str(got) if isinstance(got, str) and got else Own(label or "Done."))

    _SEND = re.compile(r'^Send "(?P<text>.*)" to (?P<who>.+?)(?: on (?P<app>[^"]+?))?\??$', re.S)

    def _step(self, question: str) -> Step:
        """The question of an older action as a step like the others: does it cost money or delete
        for good, whom it is for, and what was in front when he was asked."""
        from . import agent
        line, m = question.rstrip("? "), self._SEND.match(question)
        text = m["text"] if m else ""
        kinds = agent.hard_kinds(line, ignore=text, screen=True)
        try:
            at, now = self._front(), self._front if self.world is not None else None
        except Exception:                        # not known what is in front: then it changed
            at, now = "?", lambda: ""
        return Step("B", line, at, money="money" in kinds, for_good="delete" in kinds, now=now, targets=(m["who"],) if m else (),
                    text=text, place=(m["app"],) if m and m["app"] else (), known=bool(m), must=control_tier.lasting(line) and not m)

    def _front(self) -> str:
        """The window and page in front; a count of new messages in a title says nothing."""
        if self.world is None:
            return ""
        s = self.world.snapshot()
        x = s.get(s.looking_at())
        title = re.sub(r"^\W*\d+\W+|\s*\(\d+\)", "", str(getattr(x, "title", "") or ""))
        return "|".join((str(s.front), str(s.looking_at()), str(getattr(x, "site", "") or ""), title))


def about_him(app) -> str:
    """What he taught Jarvis (facts, rules, names), without the list of recent commands."""
    try:
        return str(app.memory.as_prompt()).split("Recent commands (oldest")[0].strip()
    except Exception:
        return ""


class SavedPassword:
    """One tool: the PC types a password he saved (jarvis.passwords, with every check it has:
    a real password box, exactly the saved site, looked at again right before the keys). No
    password goes in or comes out: Claude gets one of a few fixed lines."""

    NAME = "fill_saved_password"
    HIM = "Your password, in the box in front, then Enter"
    SAVE = "He can also say \"save a password\" for the next time."

    def __init__(self, app, still=None, world=None):
        """still() -> bool: is a password box in front that waits for his typing? None: not
        known, so he says when he is done."""
        self.app, self.still, self.world = app, still, world
        self._told: tuple | None = None          # (the page, the address, what he was told)
        self._whether: list = []                 # (his order and when, the name) he was asked about once
        self._times: dict[str, float] = {}       # his order's words -> when he last said them

    # ---- a page that only looks like his ----

    def saved(self) -> list:
        """The saved names and addresses, from the store the check has just used."""
        from . import passwords as pw
        try:
            return pw._store.entries() if pw._store is not None else []
        except Exception:
            return []

    def _page(self) -> tuple[str, str]:
        """(id, title) of what is in front."""
        try:
            s = self.world.snapshot()
            at = s.looking_at()
            return at, str(getattr(s.get(at), "title", "") or "")
        except Exception:
            return "", ""

    def _meant(self, place: str, words: str) -> str:
        """The address of a saved one that this page looks like, or that he or the page's title
        names. place: "" when the address isn't known."""
        title = self._page()[1]
        for e in self.saved():
            if alike(place, e.sites) or _names_it(e.name, f"{words} {title}"):
                return ", ".join(e.sites)
        return ""

    def _wrong_page(self, place: str, sites: str, said) -> Done:
        """Never filled in, never saved for this address, and he is not asked to type it here.
        Only when he answers that the address is right it is his to type."""
        place, sites = _address(place), _address(sites)
        line = f"This is {place}, your password is saved for {sites}. I did not fill it in."
        told, at = self._told, self._page()[0]
        if told is not None and told[1] == place and self._insists(said, told[2]):
            return Done(False, f"Still not filled in, and not saved for {place}. Tell him: if he is "
                               "sure of the address he can type it himself.")
        self._told = (at, place, line)
        return Done(False, line, ask=line, need="choice")

    @staticmethod
    def _insists(said, line: str) -> bool:
        return getattr(said, "asked", "") == line and not allow.refuses(str(said))

    def no_turn(self, said) -> str:
        """Why he is not to be asked to type anything on the page in front ("" = he may be)."""
        if self._told is None or not self._told[0] or self._told[0] != self._page()[0] or \
                self._insists(said, self._told[2]):
            return ""
        return f"{self._told[2]} Don't ask him to type anything on this page."

    def _his(self, why: str) -> Done:
        """None that fits: he types it himself, Jarvis waits and goes on."""
        ready = (lambda: not self.still()) if self.still is not None else None
        return Done(False, f"{why} He is asked to type it himself.", ask=self.HIM, need="him",
                    step=Step("C", self.HIM, ready=ready))

    def specs(self) -> list[dict]:
        return [{"name": self.NAME,
                 "description": "The PC types the password he saved for this site or app into the "
                                "password box that has the cursor (click that box first). For "
                                "any order to get in, sign in or open his account; when that "
                                "isn't clear, he is asked. You never see it.",
                 "input_schema": {"type": "object", "properties": {
                     "name": {"type": "string", "description": "The name he gave it, only if he "
                                                               "said one."},
                     "enter": {"type": "boolean", "description": "Press Enter after it: when he "
                                                                 "wants to get in."}}}}]

    def label(self, name: str, args: dict) -> str:
        return "Typing your saved password"

    def fits(self) -> list:
        """The saved ones that fit the box in front; nothing is typed."""
        from . import passwords as pw
        try:
            pw.HTTPS_ONLY = True
            return pw.fits_here() if pw._on else []
        except Exception:
            log.debug("control mode: which password fits?", exc_info=True)
            return []
        finally:
            pw.HTTPS_ONLY = False

    @staticmethod
    def _site(one) -> str:
        return f"{one.name} {' '.join(one.sites)}" if one is not None else ""

    def _asks(self, args: dict, said) -> tuple[str, Any]:
        """(does his order ask for it?, the saved one it would be). Only his own words count,
        never a page or a title. They count for the site he had in front as he spoke, or one he
        names; for another one he is asked."""
        from . import passwords as pw
        name, fits = " ".join(str(args.get("name") or "").split())[:60], self.fits()
        fits = pw._named(name, fits) if name else fits
        one = fits[0] if len(fits) == 1 else None
        words = " ".join(meant.heard(said))
        named = one is not None and (_names_it(one.name, words) or any(
            _names_it(x, words) for site in one.sites for x in site.lower().split(".")
            if len(x) > 3 and x not in _ENDINGS))
        got = meant.enters(said, self._site(one))
        moved = getattr(said, "moved", None)
        if got == meant.YES and one is not None and not named and moved is not None and moved():
            got = meant.ASK
        return got, one

    def run(self, name: str, args: dict, said: str, cancel) -> Done:
        when = self._order(said)
        got, one = self._asks(args, said)
        if got == meant.NO:
            return Done(False, "He didn't ask to sign in, his order is about something else, so nothing "
                               "was typed. Do what he asked without it.", his="I didn't sign in: you didn't ask for that.")
        if got == meant.YES:
            return self._fill(args, said, cancel, args.get("enter") is True and meant.submits(said, self._site(one)))
        order = when, one.name if one is not None else ""
        if one is None or order in self._whether:
            return Done(False, "Nothing was typed: he was asked and didn't say yes." if one is not None else
                        "Nothing was typed: no saved password fits here, and it isn't clear that he "
                        "wants to sign in. Ask him in one line what he wants.")
        self._whether = [*self._whether, order][-20:]
        line = f"Sign in to {one.name} with your saved password?"
        return Done(False, "It isn't clear that he wants to sign in. He is asked.", ask=line,
                    step=Step("B", line, one.name, easy="do",
                              now=lambda: next((e.name for e in self.fits() if e.key == one.key), "")),
                    go=lambda cancel=None: self._fill({"name": one.name}, said, cancel, True))

    def unnamed(self, name: str, args: dict, said, cancel=None) -> tuple[bool, str, Any]:
        """A sign-in that Claude didn't name before it read the page: does his order ask for it? `run` has
        its own question for every other case."""
        got, one = self._asks(args, said)
        return got == meant.YES, f"Sign in{f' to {one.name}' if one is not None else ''} with your saved password?", None

    def _order(self, said) -> tuple[str, float]:
        """His words and when he said them: the same words later are a new order. What goes on after a
        question has no time of its own, it belongs to the last such order (as in control_see)."""
        words, at = str(getattr(said, "request", "") or said), float(getattr(said, "at", 0.0) or 0.0)
        if at or words == str(said) and not getattr(said, "goes_on", False):
            self._times.pop(words, None)
            self._times = dict([*self._times.items(), (words, at)][-40:])
        return words, self._times.get(words, 0.0)

    def _fill(self, args: dict, said, cancel, enter: bool) -> Done:
        from . import passwords as pw, typer
        from .tools import Question, ToolError
        words = str(getattr(said, "request", "") or said)
        app = self.app
        app.tools.screen_allowed = not getattr(said, "unsure", False)
        if not pw._on:
            return Done(False, "Saved passwords are switched off on this PC.")
        pw.HTTPS_ONLY = True
        try:
            got = app._plan_for("password", {
                "op": "type", "name": " ".join(str(args.get("name") or "").split())[:60],
                "enter": enter}).run()
        except ToolError:
            return Done(False, "The saved passwords can't be reached now.")
        finally:
            pw.HTTPS_ONLY = False
        if cancel is not None and cancel.is_set():
            return Done(False, "Stopped.", unsure=True)
        if isinstance(got, Question):            # the names he gave them, nothing else
            return Done(False, got.text, ask=got.text, need="choice")
        t = str(got or "")
        if t == typer.TYPED_SECRET or t.startswith("Typed your password"):
            return Done(True, "The saved password is typed" + (
                " and Enter pressed." if "pressed Enter" in t else ". Enter was not pressed."))
        if not t:
            return Done(False, "Not typed: he used the PC or stopped it.")
        if t == typer.BLOCKED_KEYS or t.startswith("Something went wrong"):
            return Done(False, "It broke off: it may or may not be typed.", unsure=True)
        other = _OTHER_SITE.match(t)
        if other:
            return self._wrong_page(other["place"], other["sites"], said)
        none = _NONE_SAVED.match(t)
        if none:
            place = none["place"]
            if not place:
                return Done(False, "No saved password has that name. Leave the name out: then the "
                                   "one for this page is used, if there is one.")
            sites = self._meant(place, words)
            if sites:
                return self._wrong_page(place, sites, said)
            return self._his("No saved password fits here. " + self.SAVE)
        if t.startswith("I couldn't read the saved"):
            return self._his("The saved one can't be read. " + self.SAVE)
        if t == pw.NOT_PW:
            return Done(False, "The cursor isn't in a password box: click that box first.")
        if t in (pw.AT_PC, pw.CHANGED, pw.NOT_HTTPS, pw.NO_LABEL, pw.OTHER_FRAME, pw.NO_PAGE):
            return Done(False, t)                # nobody can say whose box it is: not "type it"
        why = t if t == pw.NEVER_BOX else "The PC doesn't type passwords on this page."
        if self._meant("", words):               # he means a saved one, and it doesn't go here
            return Done(False, why)
        return self._his(why)


# The lines of jarvis.passwords about the address.
_OTHER_SITE = re.compile(r"Your .+ password is saved for (?P<sites>.+), not for (?P<place>\S+), so I")
_NONE_SAVED = re.compile(r"No password is saved (?:for (?P<place>\S+)\. |as )")
_ENDINGS = frozenset("www com co net org gov ac edu".split())      # "sbi.co.in" is sbi


def _address(text: str) -> str:
    """As he can read it: letters of another alphabet in an address show as xn--..."""
    t = str(text).lower()
    if not t.isascii():
        t = ".".join(x if x.isascii() else "xn--" + x.encode("punycode").decode("ascii")
                     for x in t.split("."))
    return re.sub(r"[^\w.:, -]", "", t)[:120]


def _letters(host: str) -> str:
    """A host as it looks at a glance: "xn--..." read out, look-alike letters and digits folded."""
    from .agent import _plain
    out = []
    for x in str(host).lower().split("."):
        if x.startswith("xn--"):
            try:
                x = x[4:].encode("ascii").decode("punycode")
            except (UnicodeError, ValueError):
                pass
        out.append(x)
    return _plain(".".join(out)).lower().translate(str.maketrans("0135$", "olies")).replace("rn", "m")


def alike(place: str, sites) -> bool:
    """Could he take this address for one of the saved ones? The saved name inside it
    ("hdfcbank-login.co"), or a part of it that is nearly that name ("hdfcbamk.com")."""
    from difflib import SequenceMatcher
    seen = _letters(place)
    parts = [x for x in re.split(r"[.\W_]+", seen) if x]
    flat = "".join(parts)
    for site in sites:
        names = [x for x in _letters(site).split(".")[:-1] if x not in _ENDINGS]
        m = re.sub(r"[\W_]+", "", names[-1]) if names else ""
        if m and (m in parts or len(m) >= 4 and (m in flat or any(
                SequenceMatcher(None, m, x).ratio() >= 0.8 for x in parts))):
            return True
    return False


def _names_it(name: str, text: str) -> bool:
    w = re.findall(r"\w+", str(name).lower())
    return bool(w) and len("".join(w)) >= 3 and \
        re.search(r"\b" + r"\W+".join(map(re.escape, w)) + r"\b", str(text).lower()) is not None


def make_parts(app) -> tuple[list, object]:
    """The parts that exist here, and the World among them."""
    from .control_risky import Risky
    parts, world, see, hands = [], None, None, None
    try:
        from .control_world import World
        world = World(app)
        parts.append(world)
        from .control_see import See
        see = See(app, world)
        parts.append(see)
        from .control_hands import Hands
        hands = Hands(app, world, see)
        parts.append(hands)
    except Exception:
        log.exception("control mode: a part of the conversation is missing; going on without")
    parts.append(Risky(app, world))
    parts.append(SavedPassword(app, getattr(hands, "password_waits", None), world))
    parts.append(Old(app, taken={s["name"] for p in parts for s in p.specs()} | cb.CORE_NAMES, world=world, hands=hands))
    return parts, world


# ---- 3. the conversation on the app -----------------------------------------------------------

class _Ui(cb.NoUi):
    """The box and the queue, for one request."""

    def __init__(self, talk: "Talk", run, words: str, steps: list | None = None):
        self.talk, self.run, self.words, self.steps = talk, run, words, steps
        self.halts = steps is not None and hasattr(talk.control, "gives_way")       # one beside it has no turn to give

    def began(self, job) -> None:
        if self.steps is not None:
            self.talk._job, job.did = job, self.steps
            if self.halts:
                self.run.task.job = job

    def gives_way(self) -> bool:
        return self.halts and self.talk.control.gives_way(self.run)

    def joins(self, said, order=None) -> bool:
        return self.halts and self.talk.control.join(self.run.task, said, order)

    def joined(self, whose) -> None:
        if whose is not None:
            self.talk.control.floor.dealt_with(whose.uid)

    def stops(self, order=None) -> str:
        return self.talk.control.stop_job(self.run.task, order) if self.halts else ""

    def rests(self) -> None:
        if self.steps is None:
            self.talk.control.side_done(self.run)

    def far(self, text: str) -> None:
        if self.steps is not None:
            self.talk.far = text
            self.doing(text)

    def before(self, name: str, args: dict) -> bool | str:
        t = self.talk
        no = t.control.hold_step(self.run, name)
        if no:
            return no
        whenends.he_ran(name, args)
        if self.steps is not None:
            self.steps.append(name)
            if name not in cb.SHOWS:
                t.clear_box()                    # something new is done: the answer goes
            if t.app._duck is not None and (name in ("play", "next_episode") or name == "media" and
                                            args.get("do") == "play"):
                t.app.end_duck(pause=True, wait=True)    # what was turned down makes way
        return False

    def doing(self, text: str) -> None:
        if self.steps is not None and not self.run.dropped:
            self.talk.working(text or self.talk.far or "Working on it", self.words)

    def so_far(self, text: str) -> None:
        if text:
            self.doing(text)

    def him(self, line: str) -> bool:
        return self.talk.his_turn(line)

    def moved_on(self) -> bool:
        return self.talk.control.session.newest() > self.talk._mark


_SMALL = frozenset("""a an the my me i to in on of for at is and then also please now just can you
could with by from up down""".split())
_BACK = re.compile(r"\b(?:it|its|that|this|these|those|them|there|here|both|same|again|one|ones|other|"
                   r"usko|isko|wahan|yahan)\b", re.I)


DOWN = "I can't reach Claude right now, so I didn't do that. Say it again in a moment."


def left_of(words: str, ran: list) -> str:
    """What of his request was not done yet, for the backup brain; "" when that isn't plain.
    A piece is done when each thing it names shows in what was run, and left when not one of
    its words does and it doesn't lean on another ("close it"). Anything else: ""."""
    from . import split
    parts = [p.words for p in split.find(words) or ()]

    def toks(text) -> set:
        return set(re.findall(r"\w+", str(text).lower())) - _SMALL
    steps = [toks(json.dumps(args, ensure_ascii=False)) | toks(done.text) for _, args, done in ran]
    shown = set().union(*steps)
    done, left = set(), []
    for p in parts:
        mine = toks(p)
        things = mine - split.VERBS - _WORK
        if not left and things and things <= shown:
            done |= things
        elif mine & shown or _BACK.search(p):
            return ""
        else:
            left.append(p)
    return " and ".join(left) if done and all(s & done for s in steps) else ""


class Money:
    """What control mode spent on Claude this month, told at every remind_rs rupees more. It stops nothing (owner,
    23 Dec 2026: "do not put a limit ... Every Rs 50, it just sends me a warning"), unless limit_rs is set. It lives as long as Jarvis runs, so a
    line that came up as he closed control mode waits for the next time; after a restart the spend ledger says the rest."""

    def __init__(self, step_rs: float, ledger=None, clock=time.time, limit_rs: float = 0.0):
        self.step, self.clock, self.due = float(step_rs), clock, ""
        self.limit = float(limit_rs)             # his own setting; 0 = none
        self._lock, self._month, self._usd = threading.Lock(), "", 0.0
        self._ledger = ledger or self._read

    @staticmethod
    def _read() -> list[dict]:
        from . import spend
        return spend.read_ledger() if spend.enabled() else []

    def _month_of(self, ts: float) -> str:
        return time.strftime("%Y-%m", time.localtime(ts))

    def _roll(self) -> None:
        month = self._month_of(self.clock())
        if month == self._month:
            return
        usd = 0.0
        try:
            usd = sum(float(d.get("usd") or 0) for d in self._ledger()
                      if d.get("purpose") == "control" and self._month_of(d["ts"]) == month)
        except Exception:
            log.exception("control mode: this month's spend couldn't be read, so it counts from now")
        self._month, self._usd = month, usd

    def begin(self) -> None:
        with self._lock:
            self._roll()

    def add(self, usd: float) -> None:
        from . import spend
        with self._lock:
            self._roll()
            before, self._usd = self._usd, self._usd + usd
            if self.step > 0:
                was, now = (int(x * spend._rate / self.step + 1e-9) for x in (before, self._usd))
                if now > was:
                    self.due = f"\u20b9{now * self.step:.0f} spent so far this month on control mode's Claude."

    def over(self) -> bool:
        """Is this month's limit reached?"""
        from . import spend
        with self._lock:
            self._roll()
            return self.limit > 0 and self._usd * spend._rate >= self.limit

    def tell(self) -> str:
        with self._lock:
            text, self.due = self.due, ""
        return text


LIMIT = ("This month's limit of \u20b9{:.0f} for control mode is reached, so I didn't ask Claude. Plain orders like \"open Chrome\" "
         "or \"volume 30\" still work. For more, say \"Hey Jarvis, set the control mode limit to\" and an amount.")
KEPT_S = 3600.0        # control mode turned on again within this time still knows the last orders


class Talk:
    def __init__(self, app, control, parts=None, world=None, wire=None):
        self.app, self.control = app, control
        if parts is None:
            parts, world = make_parts(app)
        self.parts, self.world = parts, world
        self.old = next((p for p in parts if isinstance(p, Old)), None)
        if getattr(control, "session", None) is not None:
            control.session.skips = self.skips
        self.money = app.__dict__.get("control_money")
        if self.money is None:
            step = control.cfg.get("remind_rs")
            self.money = app.control_money = Money(cm.DEFAULTS["remind_rs"] if step is None else step,
                                                   limit_rs=control.cfg.get("limit_rs") or 0.0)
        self.money.begin()                       # the ledger is read now, not during his first order
        self.conv = cb.Conversation(
            wire or control_local.wire_for(app, control), parts, world, model=cb.MODEL,
            look_model=str(control.cfg.get("answer_model") or ""), count=self._count,
            about=self._about(), switches=cb.his_switches(control.cfg))
        kept = app.__dict__.pop("control_kept", None)
        if kept and time.monotonic() - kept["at"] < KEPT_S:      # he turned it on again: it goes on from there
            self.conv.early = list(kept["orders"])
            if hasattr(world, "go_on_from"):
                world.go_on_from(kept["world"])
        self.permit = allow.Permit()             # the one step that waits for "allowed"
        self.by_him = False                      # he types something himself right now
        self.last_at = -1e9                      # when words last proved to be for Jarvis
        self._words, self._steps = "", []        # what runs now
        self._job, self.far = None, ""           # ... as control_job.Job, and how far it is: "Page 4 of 9 read"
        self.answer_up = False
        self.names: frozenset = frozenset()      # words of the open titles

    @classmethod
    def make(cls, app, control) -> "Talk | None":
        """None: today's path (switched off, a dry run, or a brain that isn't Claude)."""
        if not control.cfg.get("conversation") or getattr(app, "dry_run", False) or \
                not cb.Wire.usable(getattr(app, "brain", None)):
            return None
        try:
            return cls(app, control)
        except Exception:
            log.exception("control mode: no conversation; every request goes the usual way")
            return None

    def _about(self) -> str:
        """What he taught Jarvis (facts, rules, names), fixed for this session."""
        text = about_him(self.app)
        return f"What you know about him:\n{text}" if text else ""

    def start(self) -> None:
        self.last_at = time.monotonic()          # he opened the mode to say something
        allow.warm()
        watch = getattr(self.world, "watch", None)
        if watch is not None:
            watch()
        if isinstance(self.conv.wire, control_local.LocalWire):
            self.conv.wire.open(self.conv)       # the local model is loaded ahead

    def end(self) -> None:
        stop = getattr(self.world, "stop", None)
        if stop is not None:
            stop()
        self.over = True                         # a request that still runs shows and keeps nothing
        self.permit.drop()
        if getattr(self.app, "tools", None) is not None:
            self.app.tools.chat_by_name = None
        allow.forget()
        self.by_him = False
        self._choices, self._steps, self._words, self._lead = (), [], "", ""
        try:                                     # in memory only
            self.app.control_kept = {"at": time.monotonic(), "orders": self.conv.keepsake(),
                                     "world": self.world.keepsake() if hasattr(self.world, "keepsake") else {}}
        except Exception:
            log.debug("control mode: nothing kept for the next time", exc_info=True)
        self.conv.close()
        if isinstance(self.conv.wire, control_local.LocalWire):
            self.conv.wire.close()

    def ready(self) -> None:
        """He starts to speak: read what is open, so it is there when he stops."""
        for p, name in ((self.world, "begin"), *((p, "prewarm") for p in self.parts)):
            fn = getattr(p, name, None)
            if fn is not None:
                try:
                    fn()
                except Exception:
                    log.debug("control mode: couldn't read ahead", exc_info=True)

        self.read_names()

    def read_names(self) -> None:
        """The words in the titles that are open now, for the local gate."""
        try:
            s = self.world.snapshot()
            text = " ".join([*(f"{w.app} {w.title}" for w in s.windows),
                             *(f"{t.site_name} {t.title}" for t in s.tabs)])
        except Exception:
            return
        self.names = frozenset(x for x in re.findall(r"\w+", text.lower())
                               if len(x) > 3 and x not in _DULL)

    offered_at = -1e9                            # when he was shown a line that wasn't sent

    def _early_enough(self) -> bool:
        now = time.monotonic()
        return now - self.last_at < MAYBE_S or now - self.offered_at < AGAIN_S

    def maybe(self, text: str) -> bool:
        """Not plainly for Jarvis, but Claude is asked."""
        return self._early_enough() and short_and_unclear(text, self.names)

    def late(self, text: str) -> bool:
        """The same after a long silence: he is shown it, and nothing is sent."""
        return not self._early_enough() and short_and_unclear(text, self.names)

    def only_maybe(self, *hearings) -> bool:
        """Does none of these hearings show that he means Jarvis?"""
        from .control_live import judge
        return not self.recent() and not any(for_jarvis(h, False, judge, self.names) for h in hearings if h)

    def recent(self) -> bool:
        return self.permit.waits or self.conv.waits() or \
            time.monotonic() - self.last_at < RECENT_S

    # ---- money ----

    def _count(self, usage, model: str, wake: bool) -> float:
        from . import credit, spend
        usd = spend.claude_cost(spend.claude_units(usage), model)
        self.money.add(usd)                      # before the ledger's line, so that a new month doesn't count it twice
        credit.charge(usage, model=model, purpose="control")
        return usd

    def _may_ask(self, wake: bool) -> bool:
        from . import spend
        if spend.paused("anthropic") or not getattr(self.app.brain, "claude_ok", True):
            raise cb.ClaudeDown("off", account="credit" if spend.paused("anthropic") else "")
        if self.money.over():
            raise cb.ClaudeDown("limit", account="limit")
        if wake:
            return True
        return self.control.may_ask()

    # ---- before his last word is final ----

    def said(self, text: str, meta: dict) -> Said:
        call = getattr(getattr(self.app.listener, "pc_sound", None), "call_app", None)
        sound = bool(meta.get("pc_sound"))
        gave = bool(meta.get("said_allowed")) or allow.in_order(text, meta.get("alt"))
        return Said(text, alt=str(meta.get("alt") or ""), wake=not meta.get("no_wake"),
                    sound=sound, unsure=bool(meta.get("unsure")),
                    allowed=gave or control_tier.few() and not meta.get("unsure"), gave=gave,
                    # Over PC sound only what the loopback check calls a voice in the room.
                    room=bool(meta.get("room_voice")) if sound else True,
                    at=float(meta.get("said_at") or 0.0), clip=meta.get("clip"),
                    front0=meta.get("front0"), call=str((call() if call else "") or ""))

    def now(self) -> str:
        """What is under way, for a request said meanwhile."""
        if not self._words:
            return ""
        done, job = ", ".join(self._steps[-6:]), self._job
        if job is not None and job.long():
            return f"\"{self._words}\", a long job, {len(self._steps)} steps so far: {done}"
        return f"\"{self._words}\"" + (f", so far: {done}" if done else ", just begun")

    def private(self, *hearings) -> bool:
        from . import early, passwords
        return passwords.private(*hearings) or any(
            h and early._unfinished_secret(h) for h in hearings)

    def fixed(self, text: str, alt: str | None) -> bool:
        """"Shut down", a refusal, the spend list: today's own rules, before everything."""
        from . import commands
        hit = commands.match(text, self.app.cfg["commands"].get("mode", "model"))
        if hit and hit[0] == "answer" and "turn off the computer" in str(hit[1]):
            return False                         # here it is a step that waits for "allowed"
        if hit and hit[0] != "ask":
            return True
        other = commands.match(alt, "model") if alt and hit is None else None
        return bool(other and other[0] == "jarvis_shutdown")

    def _new_tab(self, text: str, alt: str | None) -> tuple | None:
        """A new tab, when both hearings order just that and his browser is in front. "Go to" may mean an empty one
        that is open already: Claude."""
        from . import control_world, whichbrowser
        got = [_NEW_TAB.match(cm.plain(cm.after_name(t))) for t in (text, alt) if (t or "").strip()]
        if not got or not all(got):
            return None
        if not all(m["where"] in (None, "browser", "brave") or whichbrowser.is_it(m["where"]) for m in got):
            return None
        s = self._browser_in_front()
        if s is None:
            return None
        if any(m["go"] or m["ja"] for m in got) and any(control_world._BLANK.match(t.title or "") for t in s.tabs):
            return None
        return "press_keys", {"keys": "ctrl+t"}

    def _app_order(self, text: str, alt: str | None) -> tuple | None:
        """(tool, args) of the free path when both hearings order just that with one app's name, and one window of it
        is open. A page, a chat, two windows, a terminal or anything longer: None, Claude."""
        from . import quicklane, whichbrowser
        if not quicklane.enabled() or self.world is None:
            return None
        got = {(m["do"].replace(" ", ""), m["app"]) if (m := _APP_ORDER.match(cm.plain(cm.after_name(t)))) else None
               for t in (text, alt) if (t or "").strip()}
        if len(got) != 1 or None in got:
            return None
        do, name = got.pop()
        known = quicklane._app(name)
        names = {name, known, quicklane._installed(known or name)} - {None}
        if any(quicklane._refused(n.lower()) for n in names):
            return None
        if do == "open" and (hit := quicklane.decide(text, alt)) and hit[0] in ("whatsapp_open", "appletv"):
            return hit                           # their own action
        wins = _windows_of(self.world.snapshot(), names)
        if len(wins) != 1:
            return None
        if do == "close":
            return "close", {"ids": [wins[0].id], "app": wins[0].app}
        if do == "fullscreen":                   # only the browser has a free way there
            return ("app_control", {"app": "brave", "action": "full_screen"}) if known == whichbrowser.name() else None
        return "switch", {"id": wins[0].id, "app": wins[0].app}

    def _screen_order(self, text: str, alt: str | None) -> tuple | None:
        """(tool, args) when both hearings order just "open / move X on <screen>", that screen is there, and X is one
        open window ("this": the one in front) or, said with "open", one installed program that is closed. None:
        Claude. The words and the screen are jarvis.stage's."""
        from . import games, pccontrol, quicklane, stage, tools
        if not quicklane.enabled() or self.world is None or games.is_playing():    # a full-screen game: Claude
            return None
        got = {stage.placing(cm.plain(cm.after_name(t))) for t in (text, alt) if (t or "").strip()}
        if len(got) != 1 or None in got:
            return None
        opens, name, spec = got.pop()
        s = self.world.snapshot()
        screen = pccontrol.resolve_screens(spec, s.slow.screens)
        if not isinstance(screen, list) or len(screen) != 1:
            return None
        number = screen[0]["number"]
        if name == "this":
            known, wins = None, [] if opens else [w for w in s.windows if w.id == s.front]
        else:
            known = quicklane._app(name)
            names = {name, known, quicklane._installed(known or name)} - {None}
            wins = _windows_of(s, names)
        if len(wins) == 1:
            if opens and name != "this" and any(_same(t.site_name, names) for t in s.tabs):
                return None                      # a tab of that name too: which one he means is Claude's
            return "arrange", {"items": [{"id": wins[0].id, "to": "screen", "screen": number}], "app": wins[0].app}
        if wins or not opens or name == "this":
            return None
        program = quicklane._installed(known or name)        # closed: a program only, never a page or a chat
        if not program or known in quicklane._OPEN_AS or tools.is_claude(program) or \
                tools.web_app(known or program, self.app.cfg) is not None:
            return None
        return "open_app", {"name": program, "monitor": number}

    def _by_world(self, text: str, name: str, args: dict, entry: dict, meta: dict) -> str | None:
        """"Switch to / close <app>" and a move to a screen of the instant lane, by the tool Claude would call. What
        it would ask leave for, or couldn't do, goes to Claude with nothing done; the program's own question about
        unsaved work is shown."""
        said = self.said(text, meta)
        done = None
        try:
            if not (said.unsure and name == "close"):
                done = self.world.run(name, args, said, self.app._cancel)
        finally:
            self.conv.forget()
        if done is None or done.go is not None or not done.ok and not done.ask:
            for k in ("tool", "args", "source", "lane"):
                entry.pop(k, None)
            if done is None:
                return ""
            return f"The PC wanted to ask: {done.ask}" if done.ask else \
                "The PC tried this at once and couldn't:\n" + cb.fence(done.text, "from_screen")
        line = cb.plain_line(done.text)
        entry["outcome"] = "asked" if done.ask else f"done: {line}"
        self.conv.noted(done)
        self.conv.did_together(text, [(name, done)])
        if done.ask:
            self.conv.wait_for(text, done.ask)
            self._show(cb.Outcome("asked", done.ask), said, entry, meta.get("gen"))
        else:
            self.control.done_box(text, line)
        self.conv.record(text, line or done.ask)
        return None

    def _browser_in_front(self):
        """What is open now, when a window with tabs is in front. None: another program, or its tabs aren't known."""
        s = self.world.snapshot() if self.world is not None else None
        return s if s is not None and any(t.window == s.front for t in s.tabs) else None

    def _press(self, args: dict, said: Said) -> str | None:
        """A key of the instant lane goes the way of Claude's, with all its checks. None: pressed; else why not."""
        from .tools import Failed
        if (s := self._browser_in_front()) is None:
            return Failed("Another window came to the front.")
        said.front = s.front                     # Hands looks once more right before the key
        hands = next((p for p in self.parts if any(x["name"] == "press_keys" for x in p.specs())), None)
        done = hands.run("press_keys", args, said, self.app._cancel) if hands is not None else Done(False, "No keys here.")
        if done.unsure:
            return done.text                     # it was sent: told to him, never pressed again by Claude
        return None if done.ok and not done.ask else Failed(done.ask or done.text)

    def local(self, text: str, alt: str | None) -> tuple | None:
        """(tool, args) when a local lane is certain; None: Claude."""
        from . import brain, control_live, extras, fastlane, routines, split
        routines.answer(text)                    # anything but an answer closes its "delete it?" (2026-12-25)
        if self.permit.waits or self.conv.waits():
            return None
        if whenends.armed() and (hit := whenends.match(text, alt)) == ("ends_off", {"op": "cancel"}):
            return hit                           # "cancel that": the words its box tells him to say (2026-12-25)
        if cm.meaning(text)[0] or brain.taught_first(text, alt):
            return None
        if not all(for_jarvis(h, False, control_live.judge, self.names) for h in (text, alt) if h and h.strip()):
            return None                          # it may be talk in the room, by either hearing: Claude decides
        if (hit := self._new_tab(text, alt) or self._screen_order(text, alt)) is not None:
            return hit
        app, points = self.app, _POINTS.search(text)
        snap = None
        if app._extras_on():
            if fastlane.enabled():
                snap = fastlane.snapshot()
                hit = fastlane.decide(text, alt, snap)
                if hit is not None:
                    return None if _POINTS_PLAYER.search(text) else hit
            hit = extras.match(text, alt)
            if hit is not None:
                return self._app_order(text, alt) if hit[0] in TO_CLAUDE else hit
        if points or split.find(text):
            return None
        hit = app._habit_lane(text, alt, snap)
        return hit if hit is not None and hit[0] in HABITS else self._app_order(text, alt)

    # ---- one request ----

    def picture_no(self, hwnd: int = 0, exe: str | None = None, title: str = "", url: str = "") -> str:
        """May a picture of this window go to Claude? The part that reads the screen knows; without
        it by the names alone, and with none known it doesn't go."""
        from . import control_see
        see = next((p for p in self.parts if isinstance(p, control_see.See)), None)
        return see.picture_no(hwnd, exe, title, url) if see is not None else \
            control_see.no_picture(exe or "", title, url)

    def handle(self, text: str, pending: dict | None, entry: dict,
               meta: dict) -> bool | str:
        """_handle, with the rule for pictures round all of it, also today's own screen agent."""
        from . import eyes
        with eyes.guarded(self.picture_no):
            return self._handle(text, pending, entry, meta)

    def _new_order(self, text: str, alt: str | None, pending: dict) -> bool:
        """A lane asked him something ("Which one: Sony, Boat?") and these words are an order of their own."""
        from . import answers, control_live, replypick
        if pending.get("confirm") or control_live.judge(text) is None or answers.is_cancel(text, alt):
            return False
        words = set(re.findall(r"\w+", text.lower())) - _SMALL
        if any(words & (set(re.findall(r"\w+", o.lower())) - _SMALL)
               for o in replypick.options(pending.get("question")) or ()):
            return False
        return not (pending.get("fill") and answers.fill(pending["fill"], text, alt))

    def asks(self, text: str, confirm, entry: dict, meta: dict) -> bool:
        """An OK that today's path wants: it waits where all of them wait, one "allowed" is enough and it passes
        the door. False: words with a password in them, which the conversation never sees."""
        if self.private(text, meta.get("alt")):
            return False
        for k in ("tool", "args", "source", "lane"):
            entry.pop(k, None)
        self._instant_ok(text, confirm, entry, meta)
        return True

    def _alone(self, account: str):
        """Claude can't be reached: today's path goes on by itself, and this says of each tool why not, or ""."""
        why = {"credit": "Claude's credit has run out, so I didn't do that. Top it up at platform.claude.com, "
                         "under Billing.",
               "key": "Claude doesn't accept this PC's key, so I didn't do that. Check the key."}.get(account, DOWN)
        return lambda name=None, args=None: "" if name is not None and gate.alone(name, args) else why

    def _handle(self, text: str, pending: dict | None, entry: dict,
                meta: dict) -> bool | str:
        """Called by app._decide_and_act. False: today's path decides. Words: Claude did the
        rest and then dropped out, and today's path does only these."""
        self._aside = self._other_order(text, meta.get("alt"))
        try:
            return self._handled(text, pending, entry, meta)
        finally:
            if self._aside is not None and str(entry.get("outcome") or "").startswith("ignored"):
                self.old.asks, self._aside = self._aside, None       # nobody ordered anything
            elif line := self._was_left():
                self.control.note(line.strip())

    def _handled(self, text: str, pending: dict | None, entry: dict, meta: dict) -> bool | str:
        if (job := meta.get("job")) is not None:         # a long job goes on
            run, said, self._words, self._job, self.far = meta["gen"], job.said, str(job.said), job, job.far
            self._steps = job.did
            self.working(self.far, self._words)
            words = self._words
            if self._claude(words, said, entry, run, lambda: self._turn(
                    said, entry, meta, _Ui(self, run, words, job.did), self.app._cancel, job=job)) is not True:
                entry.update(tool="conversation", source="talk", outcome="failed: Claude stopped")
                self.control.note(DOWN)          # half of it is read: no lane of the PC takes that up
            return True
        flight = getattr(meta.get("early"), "flight", None)
        alt, asked = meta.get("alt"), meta.get("asked")
        if pending is not None and self._new_order(text, alt, pending):
            asked, pending = pending, None
        if pending is not None or passwords_in(text, alt) or self.fixed(text, alt):
            if flight is not None:
                flight.drop()
            return False
        if self._more(text):
            if flight is not None:
                flight.drop()
            entry.update(tool="conversation", source="talk", outcome="done: the next page")
            return True
        run, said = meta["gen"], self.said(text, meta)
        note = f"He means what he stopped: \"{meta['about']}\"" if meta.get("about") else ""
        if asked:
            note = (f"He had said \"{asked.get('request')}\" and was asked \"{asked.get('question')}\". If these words "
                    "answer that, do that request with them; else it is over, and only these words count.")
        self.permit.settled()
        if self._leaves_it(said, entry, run):
            return True
        if self.permit.waits:
            got = self._answered(said, entry, run)
            if got is True:
                return True
            note = got
        else:
            hit = self.local(text, alt) if not note else None
            if hit is not None:
                note = self._instant(text, hit, entry, meta)
                if note is None:
                    self.last_at = time.monotonic()
                    if flight is not None:
                        flight.drop()
                    return True
        try:
            self.conv.settle(flight, said, self.app._cancel)
            if said.unsure and not said.wake and flight is None and not self.control.may_ask_early():
                entry["outcome"] = "ignored (limit)"      # talk in the room never uses up his own orders
                return True
            if not self._may_ask(said.wake or said.unsure or flight is not None and self.conv.fits(flight, said)):
                entry["outcome"] = "ignored (limit)"
                return True
            if flight is not None and not said.wake and not said.unsure and self.conv.fits(flight, said):
                self.control.used_early()
            if not meta.get("unsure"):
                self.working("", text)
            self._words, self._steps, self.far = text, [], ""
            if meta.get("fixes"):
                self.conv.corrected()
        except cb.ClaudeDown as e:
            return self._down(text, e, entry)
        return self._claude(text, said, entry, run, lambda: self._turn(
            said, entry, meta, _Ui(self, run, text, self._steps), self.app._cancel, flight, note))

    def _claude(self, text: str, said: Said, entry: dict, run, turn) -> bool | str:
        """The order itself, or the rest of a long one: until it is over or stands still."""
        try:
            out = turn()
        except cb.ClaudeDown as e:
            return self._down(text, e, entry)
        finally:
            self._words, self._job = "", None
        if isinstance(out.his, Said):
            said = out.his                       # with what he added to it on the way
        self._show(self._routine_on(out, said), said, entry, run)
        return True

    def _down(self, text: str, e, entry: dict) -> bool | str:
        if e.account == "limit":                 # he set it: no other paid way does the order either
            entry.update(tool="conversation", source="talk", outcome="not done: this month's limit")
            self.control.note(LIMIT.format(self.money.limit))
            return True
        log.info("control mode: Claude didn't answer")
        left = "" if e.maybe else left_of(text, e.ran)
        if left or not e.done:
            self.app.prefetch_context()
            self.app.road = self._alone(e.account)
            return left or False                 # the backup, with today's lanes
        entry.update(tool="conversation", source="talk", outcome="failed: Claude stopped")
        did = cb.plain_line(" ".join(cb._few([d.text for _, _, d in e.ran])))
        self.control.note(" ".join(x for x in (
            did, "One step may or may not have happened, so check it." if e.maybe else "",
            "Then Claude stopped answering. Say again what is missing.") if x))
        return True

    _aside = None                                # the question of a routine whose wait another order ended

    def _other_order(self, text: str, alt: str | None):
        """Anything but an answer to what a routine asked ends its wait for good: no later yes or no can start its rest."""
        asks = self.old.asks if self.old is not None else None
        if asks is None or not (self.permit.waits or self.conv.waits()) or self.skips(text) or \
                asks.step is None and control_save.wish(text) or meant.agrees(text) == "yes" or control_doubt.agrees(text) or \
                allow.says(text, "", asks.text) in ("yes", "unclear") or self.app._sounds_allowed(text, alt) or allow.asks_about(text, alt or ""):
            return None
        self.old.asks = None
        return asks

    def _was_left(self) -> str:
        asks, self._aside = self._aside, None
        return f"The rest of {asks.name} was left. " if asks is not None else ""

    def _leaves_it(self, said: Said, entry: dict, run) -> bool:
        """"No, leave it" to what a routine asked: that window stays as it is, the routine goes on. "Stop" ends it all."""
        asks = self.old.asks if self.old is not None else None
        if asks is not None and not (self.permit.waits or self.conv.waits()):
            asks = self.old.asks = None          # nobody answered in time
        if asks is None or said.unsure or not said.room or not all(self.skips(h) for h in (str(said), said.alt or "") if h.strip()):
            return False
        self.permit.drop()
        self.conv.unasked()
        self.clear_box()
        self.old.entry = entry
        self._show(self._routine_on(cb.Outcome("done", "It stays open." if asks.step is None else "Not done."), said, True), said, entry, run)
        return True

    def skips(self, words: str) -> bool:
        """Is this a "no, leave it" for the window that a routine asks about, and nothing else?"""
        asks = self.old.asks if self.old is not None else None
        ws = control_words.in_full(words)
        return asks is not None and 0 < len(ws) <= 6 and _ENDS_ALL.isdisjoint(ws) and not control_save.wish(words) and \
            control_words.refused(words, asks.text) and \
            not set(ws) - control_words.NOES - control_words._DULL - _STAYS - set(control_words.in_full(asks.text))      # "no, volume 60"

    def _routine_on(self, out: cb.Outcome, said: Said, leaves: bool = False, allowed: str = "") -> cb.Outcome:
        """His answer to a routine's question is dealt with: the steps after it, when that window is closed or he leaves it.
        allowed: the question that he said "allowed" to."""
        asks = self.old.asks if self.old is not None else None
        if asks is None or out.kind in ("asked", "confirm", "not_for_me", "half", "halted", "joined"):
            return out                           # it is still being asked
        self.old.asks = None
        if out.kind in ("stopped", "leave", "later") or self.app._cancel.is_set():
            return out
        if not (leaves or asks.gone()) or asks.step is not None and out.kind == "failed":
            return replace(out, text=f"{out.text} The rest of {asks.name} was left.".strip())
        from .tools import Plan
        done = self.old._result(self.app._run_plan(Plan(f"The rest of {asks.name}", lambda: asks.rest(allowed == asks.text)), str(said), hide=False), "",
                                str(said), self.app._cancel)
        self.conv.record(str(said), done.ask or done.text)
        if done.ask and done.need != "ok":
            self.conv.wait_for(str(said), done.ask)
        kind = ("confirm" if done.need == "ok" else "asked") if done.ask else "done" if done.ok else "failed"
        return replace(out, kind=kind, text=done.ask or f"{out.text} {done.text}".strip(), confirm=done if kind == "confirm" else None)

    def _turn(self, said: Said, entry: dict, meta: dict, ui, cancel, flight=None, note="",
              sure=False, job=None) -> cb.Outcome:
        if self.old is not None:
            self.old.entry, self.old.meta = entry, meta
        t0 = time.monotonic()
        try:
            out = self.conv.resume(job, ui, cancel) if job is not None else \
                self.conv.turn(said, ui, cancel, flight, note=note, sure=sure)
        finally:
            self._bare(entry)
        entry.update(model_ms=round((time.monotonic() - t0) * 1000), brain="claude")
        return out

    over = False

    def _bare(self, entry: dict) -> None:
        """After a private page the row for the command log (and what learns from it) says that
        one was read, and keeps his words, names of tools and numbers. The old tools put goals,
        questions and answers in it, which may be the page's own words now."""
        if not self.conv.private:
            return
        for k in [k for k in entry if k not in ROW]:
            v = entry[k]
            if isinstance(v, list):
                entry[k] = [{a: b for a, b in x.items() if isinstance(b, (bool, int, float))}
                            for x in v if isinstance(x, dict)]
            elif not isinstance(v, (bool, int, float)):
                del entry[k]
        entry["read"] = self.conv.private

    def _timer(self, text: str, args: dict, entry: dict, meta: dict) -> str | None:
        """A timer of the instant lane goes the way of Claude's: his words say which one, it is named, and it can be
        taken back. What isn't clear goes to Claude, with nothing done."""
        said = self.said(text, meta)
        try:
            done = self.world.timer_now(args, said)
        finally:
            self.conv.forget()
        if done.ask or not done.ok and done.undo is None:
            for k in ("tool", "args", "source", "lane"):
                entry.pop(k, None)
            return (f"The PC wanted to ask: {done.ask}" if done.ask else
                    "The PC tried this at once and couldn't:\n" + cb.fence(done.text, "from_screen"))
        line = cb.plain_line(done.text)
        entry["outcome"] = f"done: {line}"
        self.conv.noted(done)
        self.answer(line)
        self.conv.record(text, line)
        return None

    def _instant(self, text: str, hit: tuple, entry: dict, meta: dict) -> str | None:
        """A local lane's action. None: done (or it asks him). Else what to tell Claude."""
        from .tools import Confirm, Plan, Question, ToolError
        app, (name, args) = self.app, hit
        args = Old._allowed_all(name, args, self.said(text, meta))
        if gate.tool(name, args, feature=True) is not None:
            return ""                            # not one to do at once: Claude, and his yes
        try:
            plan = Plan("New tab", lambda: self._press(args, self.said(text, meta))) if name == "press_keys" else \
                Plan(f"{'Move' if name == 'arrange' else name.title()}  \u00b7  {args.get('app')}", lambda: None) \
                if name in BY_WORLD else \
                app._plan_for(name, args)
        except ToolError as e:
            return f"The PC tried this at once and couldn't: {e}"
        if plan.ask or plan.shutdown:
            return f"The PC wanted to ask: {plan.ask}" if plan.ask else ""
        entry.update(tool=name, args=args, source="fast", lane="talk", brain="fast", model_ms=0)
        app.tools.heard, app.tools.screen_allowed = text, not meta.get("unsure")
        app.tools.agent_report = None
        self.clear_box()
        app.overlay.final(text, plan.label)
        if self.control.hold_step(meta["gen"], name):
            app._stopped(text, entry)
            return None
        if app._starts_media(name, args, plan):
            app.end_duck(pause=True, wait=True)
        box: list = []

        if name in BY_WORLD:
            return self._by_world(text, name, args, entry, meta)
        if name == "timer" and not args.get("repeat") and args.get("op") in ("set", "remind", "cancel") and self.world is not None and hasattr(self.world, "timer_now"):
            return self._timer(text, args, entry, meta)

        def go():
            box.append(app._run_plan(plan, text, hide=False))
            whenends.he_ran(name, args)
            return box[0] if isinstance(box[0], str) else None
        undo = self._volume_back(text) if name == "volume" and not args.get("app") else None
        outside = getattr(self.world, "outside", None) if name in OPENS or name == "press_keys" else None
        try:
            seen = outside(go) if outside is not None else (go(), None)[1]
        finally:
            self.conv.forget()
        got = box[0] if box else None
        report_length(app)
        if seen is not None:
            self.conv.noted(seen)
            self.conv.did_together(text, [("open", seen)])
        elif box and not failed(got):            # "undo that" is about this one now
            self.conv.noted(Done(True, plan.label or name, undo=undo))
            if name == "volume":
                way = args.get("direction")
                self.conv.ran(text, "volume", {"app": args.get("app") or "", **(
                    {"level": args.get("level")} if way == "set" else {"by": 10 if way == "up" else -10})},
                    float(self.said(text, meta).at or 0.0))
        if isinstance(got, Confirm):
            return self._instant_ok(text, got, entry, meta)
        elif isinstance(got, Question) and got.rest and self.old is not None:
            done = self.old._result(got, "", text)
            if done.need != "ok":
                self.conv.wait_for(text, done.ask)
            self._show(cb.Outcome("confirm" if done.need == "ok" else "asked", done.ask, confirm=done if done.need == "ok" else None),
                       self.said(text, meta), entry, meta.get("gen"))
        elif isinstance(got, Question):
            app._ask_back(text, got.text, None, entry, on_answer=getattr(got, "on_answer", None))
        elif failed(got) or not box:
            for k in ("tool", "args", "source", "lane"):
                entry.pop(k, None)
            return "The PC tried this at once and couldn't:\n" + \
                cb.fence(str(got or "it did not work"), "from_screen")
        else:
            entry["outcome"] = "done" + (f": {got}" if isinstance(got, str) and got else "")
            if isinstance(got, str) and got:
                self.answer(getattr(got, "box", got))      # jarvis.chats: names for the box only
            else:
                self.control.done_box(text, plan.label)
        did = seen.text if seen is not None and seen.ok and seen.opened else ""
        self.conv.record(text, " ".join(x for x in (plan.label, str(got or ""), did) if x) or name)
        return None

    def _instant_ok(self, text: str, got, entry: dict, meta: dict) -> None:
        """A local lane's action wants an OK: it waits where all of them wait."""
        said = self.said(text, meta)
        if self.old is not None:
            self.old.entry, self.old.meta = entry, meta
        stop = self.app._cancel
        done = (self.old or Old(self.app))._result(got, "", text, stop)
        if done.ask and done.need == "ok" and allow.ahead_counts(done, said, self.conv.read_at):
            done = self.conv._go(done, stop)
        out = cb.Outcome("confirm" if done.ask else "done" if done.ok else "failed",
                         done.ask or done.text, confirm=done if done.ask else None)
        self.conv.record(text, done.text if not done.ask else f"not done yet, he is asked: {done.ask}")
        self._show(out, said, entry, meta.get("gen"))

    def _volume_back(self, text: str):
        """What puts the volume back to what it is now; None when that isn't known."""
        try:
            now = self.world.snapshot().slow.volume
        except Exception:
            return None
        return None if now is None else \
            lambda: self.world.run("volume", {"level": int(now)}, Said(text), threading.Event())

    # ---- "allowed" ----

    def _answered(self, said: Said, entry: dict, run) -> str | bool:
        """His words while a step waits for "allowed". True: dealt with. Else what Claude should
        know with these words."""
        got, out, words, tries = self.permit.answer(
            said, self.conv.read_at, getattr(run, "stop", None),
            lambda: self.working("Checking your voice", str(said)))
        if out is None:
            return ""
        entry["answering"] = "a question to allow"
        if got == "stopped":                     # "terminate" while his voice was checked
            entry["confirmed"] = False
            self.conv.unasked()
            self._show(cb.Outcome("stopped", "Nothing was done.", not_done=allow.line_of(out.confirm).rstrip("?. ")),
                       said, entry, run)
            return True
        if got != "yes" and allow.loses_work(allow.line_of(out.confirm)) and allow.saves(said):
            entry["confirmed"] = False           # "save it", "allowed, save it": the other button
            self.unasked()
            self.clear_box()
            return "He was asked whether to close it without saving, and he wants it saved. Press the button " \
                   "that saves in that question now, and nothing else. It closes by itself then."
        if got != "yes" and cm.full_stop(str(said)) in ("stop", "no"):
            entry.update(confirmed=False, outcome="not allowed")         # "band karo", "no no": nothing else in it
            self.unasked()
            self.control.note(f"Not done: {allow.line_of(out.confirm).rstrip('?. ')}.")
            return True
        if allow.asks_about(str(said), said.alt):    # he is told, and the question stays as it was
            entry.update(confirmed=False, tool="conversation", source="talk",
                         outcome="answered: what \"allowed\" does")
            self._ask_ok(out, words, tries, "If you say it, I do this. If you don't, it isn't done. ")
            return True
        entry["confirmed"] = got == "yes"
        if got in ("other", "no") and self.app._sounds_allowed(str(said), said.alt):
            got = "unclear"
        if got == "early" and self.permit.back():
            # The same question stays, with the time it came up and without a try lost: his next "allowed" counts,
            # also when he says it at once.
            entry["outcome"] = "too early: asked again"
            self._lead, self.app.follow_up = "I didn't catch that. ", self.allow_text()
            return True
        got = "unclear" if got == "early" else got
        more = allow.again(got, tries, out.confirm, str(said))
        if more is not None:
            if more[0]:
                entry["outcome"] = "unclear: asked again"
                self._ask_ok(out, words, tries + 1, f"{more[1]} ")
                return True
            self.unasked()
            entry["outcome"] = "not allowed"
            self.control.note(more[1])
            return True
        if got == "yes":
            self.conv.unasked()
            self.clear_box()
            self._words = words
            if self.old is not None:
                self.old.entry = entry
            again = Said(words, wake=said.wake)
            try:
                done = self.conv.confirmed(out.confirm, out.left, again,
                                           _Ui(self, run, words, self._steps), self.app._cancel)
            finally:
                self._words = ""
                self._bare(entry)
            self._show(self._routine_on(done, again, allowed=str(out.confirm.ask or "") if allow.says(
                str(said), said.alt or "", allow.line_of(out.confirm)) == "yes" else ""), again, entry, run)
            return True
        self.clear_box()
        line = allow.line_of(out.confirm)
        if line.startswith(allow.SAVE_FIRST):
            return "He was asked whether to save the changes and he doesn't want that, so nothing was pressed. If it is " \
                   "to be closed, press the button that closes without saving: he is asked before anything is lost."
        if got == "changed":
            return f"He allowed \"{line}\", but what is on the screen changed since it was shown " \
                   "to him, so it was not done. Look, and call that step again if his request still " \
                   "needs it: he is asked anew."
        if got == "late":
            return f"He allowed \"{line}\" too late, so it was not done. Call that step again: he " \
                   "is asked anew."
        return f"He was asked to allow \"{line}\" and did not, so it is not done."

    def _ask_ok(self, out: cb.Outcome, words: str, tries: int = 1, lead: str = "") -> None:
        """Shows the step as the live page has it, and waits. For money and what is gone for
        good the box has the whole line he says (allow.full_line). No voice saved on this PC: nobody can ever
        be known by it, so he is told that at once and not asked for a line that can't work."""
        self.permit.put(out, words, tries, shown=False)
        if self.voiceless and allow.grave(out.confirm.step):
            self.control.note(f"{lead}{self.unasked()} {self.voiceless}".strip())
            return
        self._lead = lead
        self.app.follow_up = self.allow_text()

    voiceless = ""                               # no voice saved here: what he is told about paying and deleting for good
    _lead, _mark = "", 0
    last_line = ""                               # what came of the last order, for the line at the exit

    def allow_text(self) -> str:
        """The question in words, for the log, the session and a box without cards."""
        done = self.permit.done
        if done is None:
            return ""
        if done.step is not None and done.step.line.startswith(allow.SAVE_FIRST):
            return f"{self._lead}{allow.shown_line(done)}? Say \"save it\" or \"don't save it\"."
        if allow.loses_work(allow.line_of(done)):
            return f"{self._lead}{allow.shown_line(done)}. To close it all the same, say \"{control_tier.ask_word()}\"."
        return f"{self._lead}{allow.shown_line(done)}" if allow.grave(done.step) else \
            f"{self._lead}{allow.shown_line(done)}? Say \"{'yes' if done.step and done.step.easy else control_tier.ask_word()}\"."

    def show_permit(self) -> None:
        """The card of the step that waits."""
        done, box = self.permit.done, self.app.overlay
        if done is None:
            return
        card, step = getattr(box, "permission", None), done.step
        self.answer_up = True
        self.permit.showing()
        if card is None or step and step.easy:
            return self.question(self.allow_text())
        card(f"{self._lead}{allow.shown_line(done)}", money=bool(step and step.money), for_good=bool(step and step.for_good),
             seconds=max(1.0, self.permit.left()))

    def his_turn(self, line: str) -> bool:
        """A password or code he types himself: the box says so until it is over, and his keys
        are no reason to pause."""
        self.by_him, self._mark = bool(line), self.control.session.newest()
        box = self.app.overlay
        if not line:
            self.clear_box()
            return True
        self.answer_up = True
        show = getattr(box, "hand_over", None)
        if show is not None:
            show(line)
        else:
            self.question(f"{line}. Type it yourself, I'll carry on.")
        return True

    def unasked(self) -> str:
        """Nobody answered, or he stopped it. What the box should say."""
        line = self.permit.drop()
        if self.old is not None:
            self.old.asks = None                 # nothing of a routine that asked goes on either
        self.conv.unasked()
        self.conv.tidy_up()
        self.clear_box()
        return f"Not done: {line.rstrip('?. ')}." if line else ""

    # ---- what he sees ----

    def answer(self, text: str) -> None:
        """Something to read: stays until it is read, he goes on, or Esc."""
        box = self.app.overlay
        self.answer_up = True
        show = getattr(box, "answer", None)
        if show is not None:
            show(text)
        else:
            box.message(text, status="Jarvis")

    def working(self, status: str, words: str) -> None:
        """What goes on now. Beside an answer that is up, never over it."""
        box = self.app.overlay
        if self.answer_up and hasattr(box, "control"):
            box.control("working", status)
        elif status:
            box.working(status, words)
        else:
            box.thinking(words)

    def _more(self, text: str) -> bool:
        """"More", "go on" while an answer has another page: that page, at once."""
        box = self.app.overlay
        if not self.answer_up or self.conv.waits() or not _MORE.match(cm.plain(text)):
            return False
        pages = getattr(getattr(box, "_layout", None), "pages", 0)
        if not isinstance(pages, int) or pages < 2:
            return False                         # nothing more there: Claude goes on
        box.answer_next()
        self.last_at = time.monotonic()
        return True

    def clear_box(self) -> None:
        if self.answer_up:
            self.answer_up = False
            clear = getattr(self.app.overlay, "clear", None)
            if clear is not None:
                clear()

    def question(self, text: str) -> None:
        box = self.app.overlay
        self.answer_up = True
        show = getattr(box, "question", None)
        if show is not None:
            show(text, self._choices)
        else:
            box.message(text, status="Jarvis asks")

    _choices: tuple = ()

    def _show(self, out: cb.Outcome, said: Said, entry: dict, run=None) -> None:
        """The end of one request: the box, the question that waits, the log row."""
        app, c = self.app, self.control
        if out.kind == "halted":                 # it goes on by itself (control_live._work)
            entry["outcome"] = "halted"
            return
        if self._aside is not None and out.kind in ("not_for_me", "half"):       # no order: the routine waits on
            self.old.asks, self._aside = self._aside, None
        left = self._was_left()
        if left and out.text and out.kind not in ("confirm", "stopped"):
            out = replace(out, text=left + out.text)
        names = [n for n, _ in out.did]
        self.last_line = cb.plain_line(" ".join(dict.fromkeys(d.text.strip() for _, d in out.did if d.text)) or
                                       {"confirm": "", "done": out.text or "Done."}.get(out.kind, out.text))
        if self.over:
            entry.update(tool="conversation", source="talk", outcome="stopped",
                         args={"did": names, "steps": out.steps})
            return
        if out.kind == "not_for_me":
            entry["outcome"] = "ignored"
            if self.permit.back():               # someone else spoke: the step waits on
                app.follow_up = self.allow_text()
                return
            if said.wake and not said.unsure:
                c.note("I didn't understand that as something for me. Say it again?")
            else:
                app.overlay.hide()
            if said.asked:                       # someone else spoke: the question stays, once
                self._asks_again(said)
            return
        if out.kind == "half":                   # the rest of it is on its way, or never comes
            entry["outcome"] = "waits for the rest"
            if run is not None and not said.unsure:
                c.waits_for_rest(run)
            else:
                app.overlay.hide()
            return
        if out.kind == "leave":                  # as "exit control mode": what runs ends, the box says so
            entry.update(tool="conversation", source="talk", outcome="left control mode",
                         args={"did": names, "steps": out.steps})
            log.info("control mode: Claude heard that he wants to leave")
            if out.did:
                c.session.leaving = True         # the box says both
            c.end()
            return
        self.last_at = time.monotonic()
        entry.update(tool="conversation", source="talk", args={"did": names, "steps": out.steps})
        app._feed_second_brain(str(said), "conversation", {}, {"unsure": said.unsure})
        self._choices = ()
        if out.kind == "confirm":
            entry["outcome"] = "asked to confirm"        # the line may hold a name or an amount
            self._ask_ok(out, str(said), lead=left)
            if not self.permit.waits:
                entry["outcome"] = "not done: no voice saved here"
        elif out.kind == "asked":
            entry["outcome"] = "asked"
            self._choices, app.follow_up = out.choices, out.text
        elif out.kind == "said":
            entry["outcome"] = f"answered ({len(out.text.split())} words)"
            self.answer(out.text)
        elif out.kind == "stopped":
            entry["outcome"] = "stopped"
            if run is not None and run.stop_at and not c.more_waits() and not c.session.runs():
                self.stopped(out.text, out.not_done)
        elif out.kind == "joined":
            entry["outcome"] = "done: added to the job that runs"
            c.note(f"Added: {said}")
        elif out.kind == "later":                # the box is the later order's
            entry["outcome"] = "dropped: a later order took its place"
        elif out.kind == "failed":
            entry["outcome"] = "failed"
            c.note(cb.plain_line(out.text))
        else:
            entry["outcome"] = "done"
            c.done_box(str(said), cb.plain_line(out.text) or "Done.")
        app.memory.note(str(said), entry["outcome"] if not names else f"did {', '.join(names)}")

    def stopped(self, done: str = "", not_done: str = "") -> None:
        """After "terminate": at once "Stopped.", then what was done and what wasn't."""
        owner = getattr(self.world, "owner", None)
        if owner is not None:
            owner.drop()                         # "terminate": nothing undecided is ours
        box = self.app.overlay
        self.answer_up = True
        show = getattr(box, "stopped", None)
        if show is not None:
            show(cb.plain_line(done), cb.plain_line(not_done))
        else:
            self.answer(" ".join(x for x in ("Stopped.", cb.plain_line(done), not_done and
                                             f"Not done: {cb.plain_line(not_done)}") if x))

    def _asks_again(self, said: Said) -> None:
        if getattr(self, "_kept", None) == said.asked:
            return
        self._kept = said.asked
        self.conv.wait_for(said.request.rsplit(". ", 1)[0], said.asked)
        self.app.follow_up = said.asked

    # ---- beside a running request ----

    @staticmethod
    def done_with(label: str, undo) -> Done:
        return Done(True, label, undo=undo)

    def side_hit(self, words: str, alt: str | None, running: str) -> tuple | None:
        """What this PC itself is certain of and can do beside a running order, without asking Claude: the volume,
        pause and next in what plays, a timer, the time, a note. (tool, args), or None: Claude decides."""
        hit = self.local(words, alt)
        if hit is None and not (self.permit.waits or self.conv.waits()):
            if _CLOCK.search(cm.plain(words)):
                return "clock", {}
            m = _NOTE.match(words.strip(" ."))
            if m and len(m[1].split()) > 1 and not _POINTS.search(m[1]) and not _WRITES_NOW.search(running):
                return "note", {"text": m[1]}
        if hit is None:
            return None
        name, args = hit
        sure = {"volume": True, "clock": True, "timer": args.get("op") in ("set", "remind", "left"),
                "media": args.get("action") in MEDIA_DO}.get(name)
        if not sure or gate.tool(name, args, feature=True) is not None or name == "media" and _PLAYS_NOW.search(running):
            return None                          # "play jazz", then "next song": in their order
        return hit

    def beside(self, words: str, flight) -> str:
        """A request said while another runs, already asked of Claude: "beside" (it needs no
        window: done now), "stop" (he doesn't want the running one any more), "join" (it belongs to the long
        job that runs) or "" (it waits its turn)."""
        if flight is None or not flight.finished.wait(cb.CALL_S) or flight.error is not None:
            return ""
        names = {c.name for c in flight.got}
        which = next((c.args for c in flight.got if c.name in ("stop_running", cb.JOIN) and isinstance(c.args, dict)), {}).get("order")
        job = self._job
        if "stop_running" in names:              # of several long ones another may be meant: that waits its turn
            other = self.control.session.job(which) is not None if which is not None else self.control.session.several()
            return "" if job is not None and which != job.order and other else "stop"
        if cb.JOIN in names and names <= {cb.JOIN, "want"}:
            return "join"
        if names & {"media", "play"} and _PLAYS_NOW.search(" . ".join([self._words, *self.control.ahead_of(words)])):
            return ""                            # two orders for the player: one after the other
        return "beside" if names and all(c.name in BESIDE or self.conv.no_window(c.name, c.args)
                                         for c in flight.got) else ""

    def run_beside(self, task, run, entry: dict, meta: dict, flight) -> None:
        from . import eyes
        with eyes.guarded(self.picture_no):
            self._run_beside(task, run, entry, meta, flight)

    def _run_beside(self, task, run, entry: dict, meta: dict, flight) -> None:
        said = self.said(task.words, meta)
        # A step after it that needs the window ("find my resume and open it") waits until no other order has the windows.
        said.line = lambda: self.control.side_waits(run)
        try:
            out = self._turn(said, entry, dict(meta), _Ui(self, run, task.words),
                             run.stop, flight, sure=True)
        except cb.ClaudeDown:
            entry["outcome"] = "failed: Claude didn't answer"
            return
        self._show(out, said, entry, run)


# What a row of the command log may say in words after a private page was read.
ROW = frozenset("""t mode heard heard_2 heard_hi answering audio tool args source lane brain outcome
read confirmed pre_allowed model_ms""".split())


def passwords_in(*hearings) -> bool:
    from . import passwords
    return passwords.private(*hearings)
