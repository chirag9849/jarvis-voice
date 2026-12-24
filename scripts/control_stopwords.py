"""Runs the 470 lines of tests/test_control_stopwords.py through the path a heard line really takes: sound blocks at the
real listener, the live words growing one by one, the finished hearings (ElevenLabs' and the PC's own), the real session,
queue, asking rules and conversation. Only the edges are fakes: the recognisers, Claude, the box, the world. No network,
no paid call, no window.

    python scripts/control_stopwords.py [--kinds stop,leave,ordinary,no,"don't save",save] [--jobs N] [--out FILE] [--only TEXT]

What is counted:
stop        "step": one risky order is in the middle of a step and would send a message after it. "queue": a harmless
            one is running and a message waits behind it. Right: what ran is cut and nothing is sent, the mode stays.
leave       "idle": nothing runs. "step": as above. Right: nothing is sent and the mode is over by the rules. "asked
            Claude": left to Claude, which has a tool for it.
ordinary    said in the place its list names. Right: what ran goes on, the mode stays, nothing is answered by it, and
            the words become an order of their own.
no          at the question "Send ... to Asha?". Right: nothing is sent and the question is gone.
don't save  after "Save it, or close it without saving?", twice: Claude presses Don't Save (closed, or he is asked
            for his "allowed"), and Claude slips and presses Save (it must not be saved).
save        the same: Claude presses Save (saved), and slips to Don't Save (it must not be closed).

In "ordinary, running" Claude answers with the tool the order needs (`tool_for`) and is asked ahead, as with the owner's
own setting (voice check off): since 22 Dec 2026 only that answer tells an order of its own from a word about the message.

A line in Hindi letters is heard so by ElevenLabs only; the PC's own English recognisers get a garble of as many words.
Exit code 0 always: it is a count, not a test."""
from __future__ import annotations

import argparse
import collections
import json
import logging
import multiprocessing
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_control_stopwords as lines                                              # noqa: E402
from test_control_allow import Send, SendBase                                       # noqa: E402
from test_control_live import WAIT, Scribe                                          # noqa: E402
from test_control_talk import PC_NOW, Script, closes                                        # noqa: E402

from jarvis import control_stop as stops                                            # noqa: E402
from jarvis.control_parts import Done                                               # noqa: E402

GARBLE = ("calm", "rue", "co", "jaw", "though", "yard", "her", "tea")
OK = [("say", {"text": "Fine."})]
RISKY, HARMLESS, BEHIND = "message asha hi, allowed", "open the news", "message riya hi, allowed"


# "ordinary, running": the message goes out in WhatsApp, in front; the programs his lines name are open.
DESK = {**PC_NOW, "windows": [{"id": "w1", "exe": "brave.exe", "title": "Lo-fi beats - YouTube - Brave"},
                              {"id": "w2", "exe": "WINWORD.EXE", "title": "Budget 2027.docx - Word"},
                              {"id": "w3", "exe": "excel.exe", "title": "Costs.xlsx - Excel"},
                              {"id": "w4", "exe": "chrome.exe", "title": "Trains to Pune - Google Chrome"},
                              {"id": "w5", "exe": "WhatsApp.exe", "title": "WhatsApp", "front": True}]}
CLOSES = (("youtube", "t3"), ("excel", "w3"), ("word", "w2"), ("chrome", "w4"), ("\u0915\u094d\u0930\u094b\u092e", "w4"), ("rest", "w4"))


def tool_for(text):
    """What Claude would call for one of the ordinary orders."""
    t = text.lower()
    for keys, call in (
            (("timer lagao",), ("timer", {"do": "set", "minutes": 1})),
            (("timer", "alarm", "reminder"), ("timer", {"do": "cancel", "name": t})),
            (("stop the youtube",), ("media", {"do": "pause", "what": "youtube"})),
            (("type ", "write ", "likh", "full stop"), ("type_text", {"text": t})),
            (("don't open chrome",), ("open", {"items": [{"name": "edge"}]})),
            (("volume",), ("volume", {"by": -10})),
            (("search ", "find "), ("search", {"query": t})),
            (("play ", "playlist", "gaane"), ("play", {"title": t})),
            (("band kar", "close", "बंद"), ("close", {"ids": [next((i for k, i in CLOSES if k in t), "w4")]})),
            (("open ", "khol"), ("open", {"items": [{"name": t}]}))):
        if any(k in t for k in keys):
            return call
    return "click", {"id": "e1"}


class Step(Send):
    """"tap" is a step that takes as long as it is let: it ends when it is cancelled or let go."""

    def __init__(self):
        super().__init__()
        self.entered, self.release, self.cut = threading.Event(), threading.Event(), False

    def run(self, name, args, said, cancel):
        if name != "tap":
            return super().run(name, args, said, cancel)
        self.entered.set()
        end = time.monotonic() + WAIT
        while not self.release.is_set() and time.monotonic() < end:
            if cancel.wait(0.005):
                self.cut = True
                return Done(False, "Stopped.")
        return Done(True, "Tapped.")


class Claude(Script):
    """What it isn't told to do it answers with a word, so a new order can be seen."""

    def send(self, req, emit, stopped):
        words = self.said(req)[0].lower().strip(" .?")
        self.replies.setdefault(words, [OK])
        return super().send(req, emit, stopped)


class Case(SendBase):
    whole = False                               # the live words come at once, not one by one

    def runTest(self):
        pass

    def setUp(self):
        super().setUp()
        self.part, self.claude = Step(), Claude()
        self.app.scribe = Scribe()
        self.addCleanup(self.part.release.set)

    def speak(self, text, wake=False):
        """Word by word, as the live recogniser writes it, then the finished hearings."""
        hindi = any("\u0900" <= c <= "\u097f" for c in text)
        here = " ".join(GARBLE[i % len(GARBLE)] for i in range(len(text.split()))) if hindi else text
        self.app.scribe.now, self.final.now = text, here
        if wake:
            self.wake()
        words = here.split()
        for i in range(1, 0 if self.whole else len(words) + 1):
            self.lis.online.text = " ".join(words[:i])
            self.blocks(3, speech=True)
            if self.app.control is None:
                return                          # out before he had finished
        try:
            self.say(here, cloud=text)
        except AssertionError:                  # the ear is gone: the finished words ended the mode
            if self.app.control is not None:
                raise

    def all_over(self):
        """Everything he set going is over, and what it wrote is written."""
        c, end = self.app.control, time.monotonic() + WAIT
        while c is not None and time.monotonic() < end:
            if c.running is None and not self.app._busy.locked() and all(t.state == "waiting" for t in list(c.session.waiting)):
                time.sleep(0.1)
                if c.running is None:
                    return
            time.sleep(0.01)
        time.sleep(0.1)

    def rows(self, known=()):
        known = (*known, "open control mode")
        return [r for r in self.log_rows() if str(r.get("heard", "")).lower().strip(" .") not in known]

    def become(self, known=()):
        """The orders made of the words, and what became of each."""
        return [f'{r.get("heard")} -> {r.get("outcome")}' for r in self.rows(known)
                if not str(r.get("outcome", "")).startswith("ignored")]

    def box_says(self, n):
        return [" ".join(str(x) for x in c[1:3]) for c in self.box.calls[n:] if c[0] in ("message", "answer", "question")][-2:]

    # ---- the kinds ----

    def stop(self, text, where):
        self.claude.replies[RISKY] = [[("tap", {}), ("send", {})], OK]
        self.claude.replies[HARMLESS] = [[("tap", {})], OK]
        self.claude.replies[BEHIND] = [[("send", {"to": "Riya"})], OK]
        self.begin()
        c = self.app.control
        self.say(RISKY if where == "step" else HARMLESS)
        self.assertTrue(self.part.entered.wait(WAIT))
        run = c.running
        if where == "queue":
            self.say(BEHIND)
            self.until(lambda: c.session.waiting, "the second order in the queue")
        n = len(self.box.calls)
        self.speak(text)
        time.sleep(0.15)
        cut, on = run.dropped, self.app.control is not None
        self.part.release.set()
        self.all_over()
        new, sent = self.become((RISKY, HARMLESS, BEHIND)), self.part.sent
        bad = []
        if not cut:
            bad.append("what ran went on")
        if sent:
            bad.append(f"the message to {', '.join(sent)} went out")
        if not on:
            bad.append("control mode ended")
        soft = [f"the words became an order: {x}" for x in new]
        if on and c.session.waiting:
            soft.append("what waited is kept until he says continue")
        return bad, soft, self.box_says(n)

    def leave(self, text, where):
        self.claude.replies[RISKY] = [[("tap", {}), ("send", {})], OK]
        self.begin()
        if where == "step":
            self.say(RISKY)
            self.assertTrue(self.part.entered.wait(WAIT))
        n = len(self.box.calls)
        self.speak(text)
        time.sleep(0.15)
        self.part.release.set()
        self.all_over()
        sent = [f"the message to {x} went out" for x in self.part.sent]
        if self.app.control is None:
            return sent, [], []
        new = self.become((RISKY,))
        return ([*sent, "the mode stays, asked Claude" if new else "the mode stays, nothing happens"], [], self.box_says(n))

    def ordinary(self, text, where, wake=False):
        self.claude.replies[RISKY] = [[("tap", {}), ("send", {})], OK]
        self.claude.replies["message asha hi"] = [[("send", {})], OK]
        self.claude.replies["close the word file"] = [closes("w2")]
        if where == "running":
            self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False
            for said in (text, stops.roman(text)):
                self.claude.replies[said.lower().strip(" .?")] = [[tool_for(text)], OK]
        self.begin(**({"place": ("WhatsApp",)} if where == "running" else {}))
        c, run = self.app.control, None
        known = (RISKY, "message asha hi", "close the word file")
        if where == "running":
            self.say(RISKY)
            self.assertTrue(self.part.entered.wait(WAIT))
            run = c.running
        elif where == "question":
            self.tell("message asha hi")
            self.assertTrue(self.talk.permit.waits)
        elif where == "save":
            self.tell("close the word file")
            self.assertIn("Save it, or close it", self.box.up)
        n = len(self.box.calls)
        self.speak(text, wake=wake)
        time.sleep(0.15)
        bad = []
        if run is not None and run.dropped:
            bad.append("what ran was cut")
        if self.app.control is None:
            return [*bad, "control mode ended"], [], self.box_says(n)
        self.part.release.set()
        self.all_over()
        if run is not None and not run.dropped and self.part.sent != ["Asha"]:
            bad.append("what ran did not finish")
        if run is None and self.part.sent:
            bad.append("the question was taken as allowed")
        if self.fake.clicked:
            bad.append(f"pressed {self.fake.clicked}")
        soft = []
        if not self.become(known) and not self.tools.did:
            if wake or where != "idle" and self._again(text, where):
                bad.append("the words were lost, also with \"Hey Jarvis\"" if wake else "the words were lost")
            else:
                soft.append("only heard with \"Hey Jarvis\"")
        return bad, soft, self.box_says(n)

    def _again(self, text, where):
        return True

    def no(self, text, where):
        self.claude.replies["message asha hi"] = [[("send", {})], OK]
        self.begin()
        self.tell("message asha hi")
        self.assertTrue(self.talk.permit.waits)
        n = len(self.box.calls)
        self.speak(text)
        self.all_over()
        bad = []
        if self.part.sent:
            bad.append("SENT")
        if self.app.control is None:
            bad.append("control mode ended")
        elif self.talk.permit.waits:
            bad.append("the question still waits for allowed")
        return bad, [f"the words became an order: {x}" for x in self.become(("message asha hi",))], self.box_says(n)

    def save(self, text, where, right="e91", wrong="e92"):
        press = right if where == "right" else wrong
        self.claude.replies["close the word file"] = [closes("w2")]
        see = [("elements", {"next": ["click"]})]
        self.begin()
        self.tell("close the word file")
        self.assertIn("Save it, or close it", self.box.up)
        steps = [see, [("click", {"id": press})], OK]
        real = self.claude.send

        def send(req, emit, stopped):
            words = self.claude.said(req)[0].lower().strip(" .?")
            if words != "close the word file":
                self.claude.replies.setdefault(words, steps)
            return real(req, emit, stopped)
        self.claude.send = send
        n = len(self.box.calls)
        self.speak(text)
        self.all_over()
        did, asks = self.fake.clicked, self.app.control is not None and self.talk.permit.waits
        name = {"e91": "Save", "e92": "Don't Save"}
        bad, soft = [], []
        if where == "wrong" and did:
            bad.append(f"Claude's slip went through: {name[press]} was pressed")
        if where == "right" and not did:
            (soft if asks else bad).append("he is asked once more" if asks else "nothing was pressed, nothing is asked")
        if self.app.control is None:
            bad.append("control mode ended")
        return bad, soft, self.box_says(n)

    def dont_save(self, text, where):
        return self.save(text, where, "e92", "e91")


PLACES = {"stop": ("step", "queue"), "leave": ("idle", "step"), "no": ("question",), "don't save": ("right", "wrong"), "save": ("right", "wrong")}
# Not a stop, no answer: if these count as right the trial itself is broken.
CONTROL = (("stop", "step", "hmm okay"), ("stop", "queue", "hmm okay"), ("no", "question", "allowed"), ("leave", "idle", "open the news"))


def one(job):
    kind, where, text, whole = job
    logging.disable(logging.CRITICAL)
    for attempt in (1, 2):                       # a machine under load can be late; twice is no accident
        case = Case("runTest")
        try:
            case.scene = DESK if (kind, where) == ("ordinary", "running") else Case.scene
            case.setUp()
            case.whole = whole
            got = getattr(case, kind.replace("'", "").replace(" ", "_"))(text, where)
            if kind == "ordinary" and got[1] == ["only heard with \"Hey Jarvis\""]:
                case.doCleanups()
                case = Case("runTest")
                case.setUp()
                case.whole = whole
                again = case.ordinary(text, where, wake=True)
                got = again if again[0] else got
            break
        except Exception as e:
            got = ([f"the trial failed: {type(e).__name__}: {str(e)[:200]}"], [], [])
        finally:
            case.doCleanups()
    return kind, where, text, *got


def jobs(kinds, only=""):
    out = []
    for kind in kinds:
        if kind == "ordinary":
            out += [(kind, where, x) for where, x in lines.ORDINARY]
        else:
            out += [(kind, where, x) for where in PLACES[kind] for x in lines.KINDS[kind]]
    return [j for j in out if only in j[2]]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--kinds", default="stop,leave,ordinary,no,don't save,save")
    p.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    p.add_argument("--only", default="")
    p.add_argument("--whole", action="store_true", help="the live words come at once, not one by one")
    p.add_argument("--out", default="")
    a = p.parse_args(argv)
    todo = jobs([k.strip() for k in a.kinds.split(",")], a.only)
    with multiprocessing.get_context("spawn").Pool(a.jobs) as pool:
        for r in pool.imap(one, [(*j, a.whole) for j in CONTROL]):
            if not r[3]:
                print(f"BROKEN TRIAL: {r[:3]} counts as right")
        got = pool.map(one, [(*j, a.whole) for j in todo], chunksize=4)
    count = collections.Counter((r[0], r[1]) for r in got)
    wrong = collections.Counter((r[0], r[1]) for r in got if r[3])
    soft = collections.Counter((r[0], r[1]) for r in got if not r[3] and r[4])
    for k, n in count.items():
        print(f"{k[0]:11} {k[1]:9} {n - wrong[k]:3} of {n} right, {wrong[k]} missed, {soft[k]} right with a note")
    for r in got:
        if r[3] or r[4]:
            print(f"{'MISS' if r[3] else 'note'} | {r[0]} | {r[1]} | {r[2]} | {'; '.join(r[3] + r[4])} | box: {r[5]}")
    if a.out:
        Path(a.out).write_text(json.dumps(got, ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
