"""Control mode thinking with a model on this PC instead of Claude (design note: "I would
ideally prefer if it can run equally as well on local models ... because then it will truly be
very cheap for me to continuously operate that throughout the day").

Off by default: [control_mode] brain = "claude" | "local_first" | "local".
- local_first: the local model decides; when it is too slow, fails, answers with something that
  isn't a valid call, or shows that it is lost (LocalWire._hard and _lost), Claude takes that
  turn and keeps it to its end.
- local: a bad answer is not handed to Claude. Claude still decides while the model isn't there
  (a game runs, it is loading, its file is missing, its server died). A server that died stays
  off for the rest of the session: the graphics card may have hung, and gets no new model then.

Only the wire differs (LocalWire has the interface of control_brain.Wire). What the model may
do, what waits for "allowed" and what is refused stays in the plain code behind it, the same for
both. The request is the one Claude gets; here it is only written down differently:
- the fixed part (system, tools) is one text, the same bytes every time, so that llama-server
  keeps it in its cache. The tools are shorter there: text made by code from the same specs.
- the answer is one line for each call, held to a grammar made from the same specs, so a call
  can't be malformed. It works with any model's own chat template. (A JSON schema is no good
  here: llama-server then wants the required arguments first and the others in one fixed order,
  so a model that began with "next" could never say what to look for.)
- the grammar offers only what can work now: ids that he or the model can see, no click before
  anything was listed. The prompt is not touched by that, so the cache holds.

The model file is started by brain.LocalBackup (its game check, its layers that fit, its
unloading), as a server of its own on a free port.
"""
from __future__ import annotations

import http.client
import io
import itertools
import json
import logging
import re
import select
import socket
import threading
import time
import types
from pathlib import Path

from . import brain as local_brain
from . import control_brain as cb
from . import control_later, control_meant

log = logging.getLogger("jarvis")

MAX_CALLS = 8                # calls in one reply
LONG = 6                     # steps in one request: more than that is Claude's
SLOW_S = 4.0                 # no whole call after this: Claude takes the turn
HANDED = "toolu_local_over_"      # the call that hands a half finished answer to Claude
DEFAULTS = {                 # in [control_mode]
    "brain": "claude",       # claude | local_first | local
    "local_model": "",       # "" = [llm] model_path
    "local_server": "",      # "" = [llm] server_exe
    "local_context": 16384,
    "local_gpu_layers": 99,  # fewer are tried by itself when they don't fit
    "local_slow_s": SLOW_S,
    "local_tools": "compact",     # full | compact | short
    "local_plan": False,     # it first writes in plain English what he wants, then the calls
    "local_args": [],        # more arguments for llama-server
}

HOW = """How to answer: one line for each step, in the order they should run, and nothing else: the name of the tool, a space, and its arguments as one JSON object, like
<tool> {"<argument>": <value>, "<argument>": <value>}
<tool> {}
Give every argument that his words or the open things settle; use ids exactly as they are shown. What he is told goes into say or ask, in his language and script: Hindi in Latin letters is answered the same way."""

# With local_plan: it helps a small model with Hindi in Latin letters and with "the other one".
PLAN = """Before those lines comes one that starts with #: what his words now ask for, said in plain English in one short sentence, with the names of the things he means instead of "it" or "the other one"."""


# ---- the tools as text, made from the specs ------------------------------------------------

def _kind(schema: dict) -> str:
    if schema.get("enum"):
        return "|".join(map(str, schema["enum"]))
    t = schema.get("type")
    if isinstance(t, list):
        return " or ".join(_kind({"type": x}) for x in t)
    if t == "array":
        return f"[{_kind(schema.get('items') or {})}, ...]"
    if t == "object":
        return "{" + _args(schema) + "}"
    return {"string": "text", "integer": "whole number", "number": "number",
            "boolean": "true|false"}.get(t, "any")


def _args(schema: dict) -> str:
    must = set(schema.get("required") or ())
    return ", ".join(f"{k}{'' if k in must else '?'}: {_kind(v)}"
                     for k, v in (schema.get("properties") or {}).items())


def _notes(schema: dict) -> list[tuple[str, str]]:
    """(argument, its description), also of the objects inside."""
    out = []
    for k, v in (schema.get("properties") or {}).items():
        if v.get("description"):
            out.append((k, v["description"]))
        inner = v.get("items") if v.get("type") == "array" else v
        if isinstance(inner, dict) and inner.get("properties"):
            out += _notes(inner)
    return out


# An id as an example in a description: "a window id (w3)", "like e7", "with ids (e12)".
_LIKE = re.compile(r",? \((?:like )?[wtef]\d+\)|,? like [wtef]\d+\b")


def tool_text(tools: list[dict], form: str = "compact") -> str:
    """full: the specs as JSON. compact: a line each, nothing left out, what several arguments
    have in common said once. short: only the first sentence of each. Without the ids that stand
    there as examples: a small model takes them for real ones and reads w3."""
    if form == "full":
        return "\n".join(json.dumps(t, ensure_ascii=False) for t in tools)
    notes = [(t["name"], n) for t in tools for n in _notes(t["input_schema"])]
    count: dict = {}
    for _, n in notes:
        count[n] = count.get(n, 0) + 1
    common = [n for n, c in count.items() if c > 2]
    out = [f"{k} ({', '.join(t for t, n in notes if n == (k, d))}): {d}" for k, d in common]
    for t in tools:
        text = t.get("description", "").strip()
        if form == "short":
            text = re.split(r"(?<=[.:]) ", text, maxsplit=1)[0]
        line = f"- {t['name']}({_args(t['input_schema'])}): {text}"
        if form != "short":
            mine = [f"{k}: {d}" for k, d in _notes(t["input_schema"]) if (k, d) not in common]
            line += "".join(f" [{m.rstrip('.')}]" for m in mine)
        out.append(line)
    return _LIKE.sub("", "\n".join(out))


# ---- the answer's grammar: only what can work now --------------------------------------------

_ID = re.compile(r"(?<![\w.])([wtef])\d{1,4}\b")


def _reads(tool: dict) -> bool:
    return "next" in (tool["input_schema"].get("required") or ())


def _letters(tool: dict, name: str, prop: dict) -> str:
    """Which ids go into this argument (w3, t5, e7, f2), from its own description; "": none."""
    if name not in ("id", "ids", "window") or (prop.get("items") or prop).get("type") != "string":
        return ""
    text = prop.get("description") or ""
    if re.search(r"\be\d+\b", text):
        return "e"
    if re.search(r"\bw\d+\b", text):
        return "w"
    return "f" if re.search(r"\bf ids?\b", f"{text} {tool.get('description', '')}") else "wt"


def _fit(tool: dict, schema: dict, ids: dict, names: list[str], blind: bool) -> dict | None:
    """The schema without texts, with the ids there are. None: it can't be called now."""
    out = {k: v for k, v in schema.items() if k not in ("description", "properties", "required",
                                                        "items", "additionalProperties")}
    if schema.get("type") == "array" and schema.get("items"):
        got = _fit(tool, schema["items"], ids, names, blind)
        return None if got is None else dict(out, items=got)
    if blind and "picture" in (schema.get("enum") or ()):
        out["enum"] = [x for x in schema["enum"] if x != "picture"]
    if schema.get("type") != "object":
        return out
    must, props = list(schema.get("required") or ()), {}
    for k, p in (schema.get("properties") or {}).items():
        letters = _letters(tool, k, p)
        if letters:
            there = [i for c in letters for i in ids.get(c, ())]
            got = None if not there else {"enum": there} if p.get("type") == "string" else \
                {"type": "array", "items": {"enum": there}, "minItems": 1,
                 "maxItems": min(len(there), p.get("maxItems") or len(there))}
        elif k == "next" and names:
            got = {"type": "array", "items": {"enum": names}, "maxItems": 4}
        else:
            got = _fit(tool, p, ids, names, blind)
        if got is not None:
            props[k] = got
        elif k in must:
            return None
    return dict(out, properties=props, required=must, additionalProperties=False)


ALONE = ("not_for_me", "wait_for_rest")       # the whole reply, and only the first one


def offered(tools: list[dict], ids: dict, first: bool = True, running: bool = False,
            blind: bool = False, order: bool = False, again=()) -> dict:
    """tool -> the schema of its arguments, for the tools that can be called now. first: nothing
    came back yet for his words; only then can they prove not to be for Jarvis. order: his words
    plainly order something, so a reading names the step it is for (it is still his words that
    decide it, before anything is read). again: readings that went round, not offered once more."""
    acts = [t["name"] for t in tools if t["name"] not in cb.CORE_NAMES and not _reads(t)]
    out = {t["name"]: _fit(t, t["input_schema"], ids, acts, blind) for t in tools
           if (first or t["name"] not in ALONE) and (running or t["name"] != "stop_running") and
           t["name"] not in again}
    if order:
        for x in out.values():
            if x and "next" in x["properties"]:
                x["properties"]["next"]["minItems"] = 1
    return {n: x for n, x in out.items() if x is not None}


_BASE = {
    "str": r'''"\"" ( [^"\\\x7F\x00-\x1F] | "\\" ( ["\\/bfnrt] | "u" [0-9a-fA-F]{4} ) )* "\""''',
    "int": r'''"-"? ( "0" | [1-9] [0-9]{0,8} )''',
    "num": r'''"-"? ( "0" | [1-9] [0-9]{0,8} ) ( "." [0-9]{1,4} )?''',
    "bool": '"true" | "false"',
    "plan": r'''"# " [^\n{}\x7F\x00-\x1F]{1,200} "\n"''',
}


def _lit(value) -> str:
    """A fixed piece of JSON as a GBNF literal."""
    return json.dumps(json.dumps(value, ensure_ascii=False), ensure_ascii=False)


def _rule(schema: dict) -> str:
    """The GBNF of one value."""
    if schema.get("enum"):
        return "( " + " | ".join(map(_lit, schema["enum"])) + " )"
    t = schema.get("type")
    if isinstance(t, list):
        return "( " + " | ".join(_rule({"type": x}) for x in t) + " )"
    if t == "array":
        one, most = _rule(schema.get("items") or {}), max(1, schema.get("maxItems") or 40)
        some = f'{one} ( ", " {one} ){{0,{most - 1}}}'
        return f'"[" {some} "]"' if schema.get("minItems") else f'"[" ( {some} )? "]"'
    if t == "object":
        return _object(schema)
    return {"integer": "int", "number": "num", "boolean": "bool"}.get(t, "str")


def _object(schema: dict) -> str:
    """The arguments: each required one, and any of the others before, between and after them."""
    props, must = schema.get("properties") or {}, set(schema.get("required") or ())
    pair = {k: f"{json.dumps(json.dumps(k) + ': ')} {_rule(v)}" for k, v in props.items()}
    need = [pair[k] for k in props if k in must]
    free = [pair[k] for k in props if k not in must]
    if not free:
        return " ".join(['"{"', ' ", " '.join(need), '"}"'])
    one = "( " + " | ".join(free) + " )"
    more = f'( ", " {one} ){{0,{len(free)}}}'
    if not need:
        return f'"{{" ( {one} ( ", " {one} ){{0,{len(free) - 1}}} )? "}}"'
    return f'"{{" ( {one} ", " ){{0,{len(free)}}} ' + f' {more} ", " '.join(need) + f' {more} "}}"'


def answer_grammar(offer: dict, plan: bool = False) -> str:
    """What one reply may be (GBNF): a line for each call; not_for_me stands alone."""
    names = {n: "c-" + n.replace("_", "-") for n in offer}
    alone, many = [r for n, r in names.items() if n in ALONE], \
        [r for n, r in names.items() if n not in ALONE]
    whole = " | ".join([*alone, f'call ( "\\n" call ){{0,{MAX_CALLS - 1}}}'])
    return "\n".join([
        f"root ::= {'plan ' if plan else ''}( {whole} )", "call ::= " + " | ".join(many),
        *(f'{r} ::= "{n} " {_object(offer[n])}' for n, r in names.items()),
        *(f"{k} ::= {v}" for k, v in _BASE.items() if plan or k != "plan")]) + "\n"


# ---- the request as text ------------------------------------------------------------------------

def _text(block) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c
    return "\n".join(x.get("text", "") if x.get("type") == "text" else
                     "(A picture. You can't see it.)" for x in c or ())


def fixed_text(req: dict, form: str = "compact", plan: bool = False) -> str:
    """System and tools: the same bytes for every request of a session."""
    system = req["system"]
    if not isinstance(system, str):
        system = "\n\n".join(b["text"] for b in system)
    return f"{system}\n\nTools (an argument with ? may be left out):\n" \
           f"{tool_text(req['tools'], form)}\n\n{HOW}" + (f"\n{PLAN}" if plan else "")


def _line(name: str, args: dict) -> str:
    return f"{name} {json.dumps(args, ensure_ascii=False)}"


def messages(req: dict, meant=None) -> list[dict]:
    """The conversation as plain chat messages, he and the model by turns (some models' own
    templates allow nothing else). meant: call id -> what the model wrote before that call."""
    names, out = {}, []
    for m in req["messages"]:
        blocks = m["content"]
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        parts, calls = [], []
        for b in blocks:
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
                calls.append(_line(b["name"], b["input"]))
            elif b.get("type") == "tool_result":
                bad = " FAILED" if b.get("is_error") else ""
                parts.append(f"[{names.get(b['tool_use_id'], 'step')}{bad}] {_text(b)}")
            elif b.get("type") == "text":
                if m["role"] == "assistant":
                    calls.append(_line("say", {"text": b["text"]}))
                else:
                    parts.append(b["text"])
        plan = next((meant[b["id"]] for b in blocks if b.get("id") in (meant or ())), "")
        text = "\n".join([*([f"# {plan}"] if plan else []), *calls, *parts])
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": m["role"], "content": text})
    now = _his_words(req)
    if now:                                      # the list of what is open came in between
        out[-1]["content"] += f"\n\n{now}"
    return out


def _turn(req: dict) -> list[dict]:
    """The messages of the request under way: from his words on."""
    msgs = req["messages"]
    for i in range(len(msgs) - 1, -1, -1):
        c = msgs[i]["content"]
        if msgs[i]["role"] == "user" and (isinstance(c, str) or not any(
                b.get("type") == "tool_result" for b in c)):
            return msgs[i:]
    return msgs


def _his_words(req: dict) -> str:
    turn = _turn(req)
    if len(turn) != 1 or isinstance(turn[0]["content"], str) or len(turn[0]["content"]) < 2:
        return ""                                # with results, the request says it itself
    words = turn[0]["content"][0].get("text", "").strip().split("\n")[0][:300]
    last = next((b for m in reversed(req["messages"][:-1]) if m["role"] == "assistant"
                 for b in reversed(m["content"]) if b.get("type") == "tool_use" and
                 b["name"] not in cb.QUIET), None)
    before = "" if last is None else \
        f"The last thing done before: {_line(last['name'], last['input'])[:300]}\n"
    return f"{before}His words now: \"{words}\""


def seen_ids(req: dict) -> dict:
    """letter -> ids the model has seen: windows and tabs as they are now, elements and files
    from any reading that still stands there."""
    def of(msgs) -> list[str]:
        out = []
        for m in msgs:
            for b in m["content"] if not isinstance(m["content"], str) else ():
                t = _text(b) if b.get("type") == "tool_result" else \
                    b.get("text", "") if m["role"] == "user" else ""
                out += [x.group() for x in _ID.finditer(t)]
        return list(dict.fromkeys(out))
    now, all_ = of(_turn(req)), of(req["messages"])
    return {c: [i for i in (now if c in "wt" else all_[-160:]) if i[0] == c] for c in "wtef"}


def _said(req: dict) -> str:
    """His words of the request under way, as he was heard first."""
    c = _turn(req)[0]["content"]
    text = c if isinstance(c, str) else c[0].get("text", "") if c else ""
    return text.strip().split("\n")[0]


def _steps(req: dict) -> list[tuple[str, str, bool]]:
    """(tool, its arguments, did it work) of this request so far."""
    calls, ok = {}, {}
    for m in _turn(req):
        for b in m["content"] if not isinstance(m["content"], str) else ():
            if b.get("type") == "tool_use":
                calls[b["id"]] = (b["name"], json.dumps(b["input"], sort_keys=True))
            elif b.get("type") == "tool_result":
                ok[b["tool_use_id"]] = not b.get("is_error")
    return [(*c, ok.get(i, True)) for i, c in calls.items()]


def _round(req: dict) -> set[str]:
    """The tools that read the same thing twice with nothing in between, or three times in all."""
    did, reads = [s[:2] for s in _steps(req) if s[0] != "look_again"], {t["name"] for t in req["tools"] if _reads(t)}
    return {a[0] for a, b in zip(did, [*did[1:], None]) if a[0] in reads and (a == b or did.count(a) > 2)}


def _by_id(name: str, args: dict, req: dict) -> dict:
    """A small model writes out the name of a file it was just shown, with its folder, where Claude
    gives its f id. The same file, so the id goes on; a name that fits none or two stays."""
    if name != "open":
        return args
    shown = {}
    for m in _turn(req):
        for b in m["content"] if not isinstance(m["content"], str) else ():
            if b.get("type") == "tool_result":
                shown.update(re.findall(r'\b(f\d+) "([^"]+)"', _text(b)))

    def words(t) -> list[str]:
        return sorted(re.findall(r"[^\W_]+", str(t or "").lower()))

    def one(it: dict) -> dict:
        if it.get("kind") != "file" or it.get("pick") or not it.get("name"):
            return it
        named = [words(it["name"]), words(f"{it['name']} {it.get('folder') or ''}")]
        fit = [i for i, path in shown.items() if words(path) in named or words(re.split(r"[\\/]", path)[-1]) in named]
        return {**{k: v for k, v in it.items() if k != "folder"}, "name": fit[0]} if len(fit) == 1 else it
    return {**args, "items": [one(it) for it in args.get("items") or ()]}


def _has_picture(req: dict) -> bool:
    return any(c.get("type") == "image" for m in _turn(req) if not isinstance(m["content"], str)
               for b in m["content"] if isinstance(b.get("content"), list) for c in b["content"])


# ---- reading the answer while it streams ----------------------------------------------------------

class Calls:
    """Takes the answer's lines piece by piece and gives each call as soon as it is whole."""

    def __init__(self):
        self.text, self._at, self._depth, self._from, self._name = "", 0, 0, 0, 0
        self._str = self._esc = False

    def feed(self, piece: str) -> list[dict]:
        self.text += piece
        out = []
        for i in range(self._at, len(self.text)):
            ch = self.text[i]
            if self._str:
                if self._esc:
                    self._esc = False
                elif ch == "\\":
                    self._esc = True
                elif ch == '"':
                    self._str = False
            elif ch == "\n" and not self._depth:
                self._name = i + 1
            elif ch == '"' and self._depth:
                self._str = True
            elif ch in "{[":
                self._depth += 1
                if self._depth == 1:
                    self._from = i
            elif ch in "}]" and self._depth:
                self._depth -= 1
                if not self._depth:
                    try:
                        args = json.loads(self.text[self._from:i + 1])
                    except ValueError:
                        args = None
                    out.append({"name": self.text[self._name:self._from].strip(), "args": args})
                    self._name = i + 1
        self._at = len(self.text)
        return out

    def plan(self) -> str:
        """What it wrote before its first call."""
        m = re.match(r"\s*# (.*)\n", self.text)
        return m[1] if m else ""


class LocalBad(Exception):
    """No usable answer from the local model. why: slow, down, malformed, cut, lost."""

    def __init__(self, why: str, more: str = ""):
        super().__init__(f"{why}: {more}" if more else why)
        self.why = why


# ---- the wire ---------------------------------------------------------------------------------------

class LocalWire:
    """control_brain.Wire's interface over a llama-server on this PC.

    server: () -> its address, or "" while there is none. claude: the wire that takes over, or
    None."""

    def __init__(self, server, claude=None, mode: str = "local_first", slow_s: float | None = SLOW_S,
                 form: str = "compact", gaming=None, mind=None, plan: bool = False):
        self.server, self.claude, self.mode = server, claude, mode
        self.slow_s, self.form, self.mind = slow_s, form, mind
        self.gaming = gaming or local_brain.gaming
        self.extra_s = slow_s or 0.0             # Flight gives Claude this much more time
        self.asked: list[dict] = []              # what came of each request, numbers only
        self._n = itertools.count(1)
        self._fixed: tuple = (None, "")
        self.plan, self._meant = plan, {}        # call id -> what it wrote before its calls

    # ---- the session (Talk) ----

    def open(self, conv) -> None:
        """Control mode begins: the model is loaded and has read the fixed part before he speaks."""
        if self.mind is not None:
            self.mind.keep(self.fixed({"system": conv.system, "tools": conv.tools}))

    def close(self) -> None:
        self._meant = {}
        if self.mind is not None:                # stopping it can take a moment: never here
            threading.Thread(target=self.mind.close, daemon=True, name="control-local-end").start()

    def fixed(self, req: dict) -> str:
        key = json.dumps([req["system"], req["tools"]], ensure_ascii=False)
        if self._fixed[0] != key:
            self._fixed = (key, fixed_text(req, self.form, self.plan))
        return self._fixed[1]

    # ---- one answer ----

    def send(self, req: dict, emit, stopped) -> tuple[str, object, str]:
        url, why = "", self._not_here(req)
        if not why:
            url = self.server() or ""
            why = "" if url else "not loaded"
        if why:
            return self._claude(req, emit, stopped, why)
        one = {"who": "local", "at": time.monotonic(), "calls": 0}
        if self.mode != "local_first":           # noted all the same: what local_first would do
            one["doubt"] = "a picture" if _has_picture(req) else self._hard(req)
        self.asked = [*self.asked[-1999:], one]
        try:
            return self._ask(url, req, emit, stopped, one)
        except LocalBad as e:
            one["bad"] = e.why
            log.info("control mode: the local model's answer failed (%s)", e)
            if stopped.is_set():
                return "", None, ""
            if one["calls"]:                     # a part runs already: it goes on from there
                emit(cb.Call(f"{HANDED}{next(self._n):04d}", "look_again", {}, "{}"))
                return "tool_use", None, ""
            if self.mode == "local" and e.why != "down" and not self.gaming():
                raise                            # (a server that died is no answer at all: Claude's)
            return self._claude(req, emit, stopped, str(e))

    def _not_here(self, req: dict) -> str:
        """Why Claude has to answer this one."""
        if self.gaming():
            return "a game runs"
        if self.mode != "local_first":
            return ""
        mine = [b for m in _turn(req) if m["role"] == "assistant" and not isinstance(m["content"], str)
                for b in m["content"] if b.get("type") == "tool_use"][-1:]
        if mine and not mine[0]["id"].startswith("toolu_local_0"):
            return "it has this request already"          # Claude's own step, or HANDED
        return "a picture" if _has_picture(req) else self._hard(req)

    # What shows that the local model is lost. Only signs it can't fake and that hold for any
    # words: how its steps went, and what kind of answer it gives to what kind of sentence.

    @staticmethod
    def _hard(req: dict) -> str:
        """Before it is asked."""
        steps = _steps(req)
        did = [s[:2] for s in steps if s[0] != "look_again"]
        if any(did.count(d) > 2 for d in did) or _round(req):
            return "the same step again"
        if sum(not ok for *_, ok in steps) > 1:
            return "two steps failed"
        if len(steps) >= LONG:
            return "many steps"
        if not steps and len(req["messages"]) > 1 and control_later.Order(_said(req), 1).corrects:
            return "he corrects"
        return ""

    @staticmethod
    def _lost(req: dict, call: cb.Call) -> str:
        """By its first call, before anybody sees it."""
        if call.name not in ("say", "ask"):
            return ""
        steps = _steps(req)
        if steps:
            return "" if steps[-1][2] else "gave up after a failed step"
        if call.name == "ask":
            return "asks before it looked"
        return "" if control_meant.only_asks(_said(req)) else "only writes, he gave an order"

    def _claude(self, req, emit, stopped, why: str):
        log.info("control mode: Claude takes this one (%s)", why)
        self.asked = [*self.asked[-1999:], {"who": "claude", "at": time.monotonic(), "why": why}]
        if self.claude is None:
            raise cb.ClaudeDown(why)
        return self.claude.send(req, emit, stopped)

    def body(self, req: dict) -> dict:
        turn = _turn(req)
        last = turn[-1]["content"]
        text = last if isinstance(last, str) else "\n".join(b.get("text", "") for b in last)
        return {
            "messages": [{"role": "system", "content": self.fixed(req)}, *messages(req, self._meant)],
            "temperature": 0.0, "max_tokens": req["max_tokens"], "stream": True,
            "stream_options": {"include_usage": True}, "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": False},
            "grammar": answer_grammar(offered(
                req["tools"], seen_ids(req), first=len(turn) == 1, running="<running>" in text,
                blind=self.mode == "local", order=not any(map(control_meant.knows, control_meant.heard(_said(req)))),
                again=_round(req) | {s[0] for s in _steps(req)[-1:] if s[0] == "look_again"}), self.plan)}

    def _ask(self, url: str, req: dict, emit, stopped, one: dict) -> tuple[str, object, str]:
        tools = {t["name"]: t for t in req["tools"]}
        got, line = Calls(), _Line(url, self.body(req))
        on = getattr(stopped, "then", None)
        if on is not None:                       # "terminate": hung up at once
            on(line.close)
        late = threading.Timer(self.slow_s, line.late) if self.slow_s else None
        if late is not None:
            late.daemon = True
            late.start()
        t0, stop = time.monotonic(), ""
        try:
            for ev in line.events():
                if stopped.is_set():
                    return "", None, ""
                _numbers(ev, one)
                choice = (ev.get("choices") or [{}])[0]
                stop = choice.get("finish_reason") or stop
                delta = choice.get("delta") or {}
                one["thought"] = one.get("thought", 0) + len(delta.get("reasoning_content") or "")
                for c in got.feed(delta.get("content") or ""):
                    call = self._call(c, tools, req)
                    if late is not None:
                        late.cancel()
                    lost = "" if one["calls"] else self._lost(req, call)
                    if lost and self.mode == "local_first":
                        raise LocalBad("lost", lost)
                    if lost:
                        one["doubt"] = one.get("doubt") or lost
                    if self.plan and not one["calls"]:
                        self._meant[call.id] = got.plan()
                    one["calls"] += 1
                    one.setdefault("first_ms", round((time.monotonic() - t0) * 1000))
                    one["last_ms"] = round((time.monotonic() - t0) * 1000)
                    emit(call)
                    if one["calls"] >= MAX_CALLS or self._ends(tools[call.name]):
                        return "tool_use", None, ""
        except (OSError, http.client.HTTPException, ValueError) as e:
            if stopped.is_set():
                return "", None, ""
            raise LocalBad("slow" if line.was_late else "down", type(e).__name__) from e
        finally:
            if late is not None:
                late.cancel()
            line.close()
            one["ms"] = round((time.monotonic() - t0) * 1000)
        if stopped.is_set():
            return "", None, ""
        if line.was_late:
            raise LocalBad("slow")
        if stop == "length":
            raise LocalBad("cut", "too long")
        if not one["calls"]:
            raise LocalBad("malformed", "no call in it")
        return "tool_use", None, ""

    @staticmethod
    def _ends(tool: dict) -> bool:
        """Nothing after this one can be right yet: it waits for what was read, or for him."""
        return _reads(tool) or tool["name"] in ("ask", *ALONE, "look_again")

    def _call(self, c: dict, tools: dict, req: dict) -> cb.Call:
        name, args = c.get("name"), c.get("args")
        if name not in tools or not isinstance(args, dict):
            raise LocalBad("malformed", "no such tool")
        why = cb.misfit(args, tools[name]["input_schema"])
        if why:
            raise LocalBad("malformed", why)
        args = _by_id(name, args, req)
        return cb.Call(f"toolu_local_{next(self._n):06d}", name, args, json.dumps(args))


def _numbers(ev: dict, one: dict) -> None:
    """Tokens read, taken from the cache and written: usage, or the server's own timings."""
    u, t = ev.get("usage") or {}, ev.get("timings") or {}
    if u:
        one["prompt"], one["out"] = u.get("prompt_tokens"), u.get("completion_tokens")
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
        if cached is not None:
            one["cached"] = cached
    if t:
        if t.get("cache_n") is not None:
            one["cached"] = t["cache_n"]
            one.setdefault("prompt", t["cache_n"] + (t.get("prompt_n") or 0))
        one["read_ms"], one["write_ms"] = t.get("prompt_ms"), t.get("predicted_ms")
        one.setdefault("out", t.get("predicted_n"))


class _Read(io.RawIOBase):
    """What the server sends, until it is hung up. On Windows neither shutdown() nor close() from
    another thread wakes a read that waits, so this one looks up every 50 ms by itself."""

    def __init__(self, sock, shut, timeout: float):
        self._sock, self._shut_by, self._wait_s = sock, shut, timeout
        self._open = sock.makefile("rb", buffering=0)        # http.client lets go of it early

    def readable(self) -> bool:
        return True

    def readinto(self, into) -> int:
        end = time.monotonic() + self._wait_s
        while not self._shut_by():
            if select.select([self._sock], [], [], 0.05)[0]:
                return self._sock.recv_into(into)
            if time.monotonic() > end:
                raise TimeoutError("nothing came")
        raise ConnectionAbortedError("hung up")

    def close(self) -> None:
        self._open.close()
        super().close()


class _Line:
    """One streamed answer over plain HTTP; close() from any thread ends it at once."""

    def __init__(self, url: str, body: dict, timeout: float = 600.0):
        host, port = url.split("//", 1)[-1].rstrip("/").split(":")
        self.was_late, self._shut, self._sock = False, False, None
        self._conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
        self._conn.response_class = lambda sock, **kw: http.client.HTTPResponse(
            types.SimpleNamespace(makefile=lambda *_: io.BufferedReader(_Read(sock, lambda: self._shut, timeout))), **kw)
        self._data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._auth = local_brain.auth(url)

    def late(self) -> None:
        self.was_late = True
        self.close()

    def close(self) -> None:
        self._shut = True
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)  # a thread that waits for it goes on
            except OSError:
                pass
        self._conn.close()

    def events(self):
        self._conn.connect()
        self._sock = self._conn.sock
        if self._shut:
            raise ConnectionAbortedError("closed")
        self._conn.request("POST", "/v1/chat/completions", self._data,
                           {"Content-Type": "application/json", **self._auth})
        r = self._conn.getresponse()
        if r.status >= 400:
            raise LocalBad("down", f"{r.status} {r.read(300).decode('utf-8', 'replace')}")
        while True:
            raw = r.readline()
            if not raw:                          # no [DONE]: the server is gone, more may have come
                raise ConnectionResetError("cut off")
            text = raw.decode("utf-8", "replace").strip()
            if not text.startswith("data:"):
                continue
            text = text[5:].strip()
            if text == "[DONE]":
                return
            ev = json.loads(text)
            if ev.get("error"):
                raise LocalBad("down", str(ev["error"])[:200])
            yield ev


# ---- the model, loaded while control mode is on -----------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ControlServer(local_brain.Brain):
    """A llama-server of control mode's own: only the starting and stopping of Brain."""

    def __init__(self, cfg: dict, fixed=lambda: ""):
        self.cfg = dict(cfg, port=cfg.get("port") or free_port())
        self.url = f"http://127.0.0.1:{self.cfg['port']}"
        self.proc, self.fixed = None, fixed

    def server_args(self) -> list[str]:
        return [*map(str, self.cfg.get("run_with") or ()), *super().server_args(), "--jinja"]

    def prime(self, timeout: float = 60.0) -> int:
        """The fixed part goes into its cache before he speaks. How many tokens it has."""
        text = self.fixed()
        if not text:
            return 0
        r = local_brain.requests.post(self.url + "/v1/chat/completions", timeout=timeout,
                                      headers=local_brain.auth(self.url), json={
            "messages": [{"role": "system", "content": text}, {"role": "user", "content": "."}],
            "max_tokens": 1, "temperature": 0.0, "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": False}})
        r.raise_for_status()
        return int((r.json().get("usage") or {}).get("prompt_tokens") or 0)


class LocalMind(local_brain.LocalBackup):
    """The model of a control mode session: loaded ahead, gone when a game starts or it ends."""

    def __init__(self, cfg: dict, make=None, clock=None):
        self.text, self._on, self.died = "", False, False
        super().__init__(cfg, idle_s=None, clock=clock, want_ready=lambda: "control mode" if
                         self._on and not self.died else None, make=make or (lambda c: ControlServer(c, lambda: self.text)))

    def keep(self, fixed: str) -> None:
        self.text, self._on = fixed, True
        self.start_watch()                       # its first look loads it

    def url(self) -> str:
        b = self._brain
        if b is None or self.died:
            return ""
        if b.alive():
            return b.url
        self._gone("ended by itself")
        return ""

    def _gone(self, why: str) -> None:
        """22 December 2026: the graphics card hung and took llama-server along. A new model on such a
        card can hang it again, so there is none until control mode is opened anew."""
        if not (self.died or self._closed):
            self.died = True
            log.warning("control mode: the local model's server %s; Claude decides for the rest of this session", why)

    def _load_locked(self, why: str, prime: bool = False) -> bool:
        if self._brain is not None and not self._brain.alive():
            self._gone("ended by itself")
        if self.died:
            raise RuntimeError("the local model's server died in this session")
        try:
            return super()._load_locked(why, prime)
        except local_brain.GameRunning:
            raise
        except Exception:                        # every number of layers failed, or it died as it read
            self._gone("could not be started")
            raise


def server_config(llm: dict, mine: dict) -> dict:
    """What LocalBackup needs, from [llm] and [control_mode]."""
    return {"backup_model": mine.get("local_model") or llm.get("model_path") or "",
            "server_exe": mine.get("local_server") or llm.get("server_exe") or "",
            "backup_gpu_layers": mine.get("local_gpu_layers", 99),
            "backup_context": mine.get("local_context", 16384),
            "backup_args": list(mine.get("local_args") or ())}


def wire_for(app, control):
    """Talk's wire: Claude's, unless [control_mode] brain says otherwise and the files are here."""
    claude = cb.Wire(app.brain)
    mine = {**DEFAULTS, **{k: v for k, v in control.cfg.items() if k in DEFAULTS}}
    if mine["brain"] not in ("local", "local_first"):
        return claude
    cfg = server_config((getattr(app, "cfg", None) or {}).get("llm") or {}, mine)
    missing = local_brain.backup_missing(cfg) if cfg["backup_model"] and cfg["server_exe"] else \
        "a model or llama-server"
    if missing:
        log.warning("control mode: no local model (%s is missing), so Claude decides", Path(missing).name)
        return claude
    mind = LocalMind(cfg)
    return LocalWire(mind.url, claude, mine["brain"], float(mine["local_slow_s"]) or None,
                     mine["local_tools"], mind=mind, plan=bool(mine["local_plan"]))
