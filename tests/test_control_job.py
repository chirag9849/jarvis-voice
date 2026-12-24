"""Control mode: an order that takes long, and the ones in between (jarvis/control_job.py, 23 Dec 2026). A scripted
Claude on a made-up PC."""
import json
import random
import threading
import time
import unittest
from unittest import mock

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_job as cj
from jarvis import control_mode as cm
from jarvis.control_parts import Done, Marks, Said
from scripts import control_talk_check as check
from tests import fake_world
from tests.test_control_cost import Kept
from tests.test_control_live import WAIT
from tests.test_control_talk import TalkBase
from tests.test_control_wish import Script, opens, want

PAGES = 40
_dice = random.Random(7)
WORDS = ["".join(_dice.choice("bcdfglmnprst") + _dice.choice("aeiou") for _ in range(3)) for _ in range(4000)]


def page(k: int, words: int = 60) -> str:
    return f"Offer {k} costs {k * 10}. " + " ".join(WORDS[(k * words + i) % len(WORDS)] for i in range(words))


def scene(words: int = 60) -> dict:
    """A browser with a sheet for his notes (t0) and forty pages."""
    return {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Sheet - Brave", "front": True},
                        {"id": "w2", "exe": "WINWORD.EXE", "title": "Budget 2027.docx - Word"}],
            "tabs": [{"id": "t0", "win": "w1", "pos": 1, "site": "sheet.com", "title": "Sheet", "showing": True},
                     *({"id": f"t{k}", "win": "w1", "pos": k + 1, "site": "shop.com", "title": f"Offer {k}"} for k in range(1, PAGES + 1))],
            "pages": {"t0": "My sheet", **{f"t{k}": page(k, words) for k in range(1, PAGES + 1)}},
            "elements": {"t0": [{"id": "e1", "label": "Notes", "role": "edit"}]}, "volume": 40}


def read(k: int, *next_):
    return [("switch", {"id": f"t{k}"}), ("look", {"what": "page", "next": list(next_ or ("switch", "type_text"))})]


def far(k: int):
    return "jot", {"found": f"Offer {k} is {k * 10}", "progress": f"Page {k} of {PAGES} read"}


def say(text):
    return [("say", {"text": text})]


class Box(cb.NoUi):
    """The queue, for a Conversation by itself: it gives way when `want` says so."""
    halts = True

    def __init__(self, want=lambda: False):
        self.want, self.lines, self.got, self.steps = want, [], [], []

    def gives_way(self):
        return self.want()

    def far(self, text):
        self.lines.append(text)

    def before(self, name, args):
        self.steps.append(name)
        return False

    def joined(self, whose):
        self.got.append(whose)


class Base(unittest.TestCase):
    def begin(self, words=60, extra=(), **sw):
        self.world, self.see, self.hands, self.pc = fake_world.make(scene(words))
        self.claude = Script()
        self.conv = cb.Conversation(self.claude, [self.world, self.see, self.hands, *extra], self.world, switches=sw)

    def turn(self, words, *replies, ui=None, cancel=None):
        self.claude.replies, n = list(replies), len(self.claude.asked)
        out = self.conv.turn(Said(words), ui, cancel)
        self.n = len(self.claude.asked) - n
        return out

    def quick(self, words, *replies):
        """Another order while a job stands still; the job's answers stay where they are."""
        left, self.claude.replies = self.claude.replies, list(replies)
        out = self.conv.turn(Said(words), Box())
        self.claude.replies = left
        return out

    def models(self, frm=0):
        return ["sonnet" if "sonnet" in r["model"] else "haiku" for r in self.claude.asked[frm:]]

    def text_of(self, k=-1):
        return json.dumps(self.claude.asked[k]["messages"], ensure_ascii=False)


class GoesOnAsLongAsItGetsOn(Base):
    def test_forty_steps_and_the_summary_from_its_notes(self):
        self.begin(words=300)
        ui = Box()
        steps = [[*(([far(k - 1)]) if k > 1 else []), *read(k)] for k in range(1, PAGES + 1)]
        out = self.turn("read all the offers and tell me the cheapest", *steps, [far(PAGES), *say("Offer 1 is the cheapest, it costs 10.")], ui=ui)
        self.assertEqual((out.kind, out.text, self.n), ("said", "Offer 1 is the cheapest, it costs 10.", PAGES + 1))
        self.assertIn("Page 9 of 40 read", ui.lines)
        self.assertLess(max(map(len, ui.lines)), 40)
        last = self.claude.asked[-1]["messages"][-1]["content"][-1]["text"]
        for k in (1, 20, 39):                    # what it noted is there at the end, however long ago the page went
            self.assertIn(f"Offer {k} is {k * 10}", last)
        self.assertNotIn(WORDS[599], self.text_of())      # the page itself isn't any more

    def test_the_talk_does_not_grow_with_the_pages(self):
        self.begin(words=300)
        self.turn("read all the offers", *(read(k) for k in range(1, PAGES + 1)), say("Done."))
        size = [len(json.dumps(r["messages"])) for r in self.claude.asked]
        self.assertLess(max(size), cj.FOLD + 10000)      # with <open>; all forty pages and steps are twice that
        for r in self.claude.asked:                      # every result has its call, his words come first
            ids = [b["id"] for m in r["messages"] for b in m["content"] if b.get("type") == "tool_use"]
            self.assertEqual(ids, [b["tool_use_id"] for m in r["messages"] for b in m["content"] if b.get("type") == "tool_result"])
            self.assertIn("read all the offers", r["messages"][0]["content"][0]["text"])
            self.assertEqual([m["role"] for m in r["messages"]], ["user", "assistant"] * (len(r["messages"]) // 2) + ["user"])
            marks = sum("cache_control" in b for m in r["messages"] for b in m["content"])
            self.assertLessEqual(marks, 3)               # and one in front of them
        self.say_after = self.turn("open paint", [opens("paint")])
        self.assertLess(len(self.text_of()), 16000)      # the next order doesn't carry all of it along

    def test_no_word_of_it_is_in_the_log(self):
        self.begin()
        with self.assertLogs("jarvis", "DEBUG") as log:
            out = self.turn("read all the offers", *([*read(k), far(k)] for k in range(1, 9)), say("Offer 1 is the cheapest."))
        self.assertEqual(out.kind, "said")
        text = "\n".join(log.output).lower()
        self.assertFalse([w for w in ("offers", "offer 3", "is 30", "page 3 of", "cheapest", *WORDS[60:90]) if w in text])

    def test_and_anthropic_keeps_most_of_it(self):
        self.begin(words=900)
        self.turn("read all the offers", *(read(k) for k in range(1, PAGES + 1)), say("Done."))
        kept = Kept()
        got = [kept.ask(req) for req in self.claude.asked]
        self.assertGreater(sum(found for found, _ in got), 2 * sum(new for _, new in got))      # else it is paid anew all the time

    def test_the_stronger_model_takes_a_long_one_over(self):
        self.begin(up="sonnet")
        self.turn("read the offers", *(read(k) for k in range(1, 10)), say("Done."))
        self.assertEqual(self.models(), ["haiku"] * cj.UP_AFTER + ["sonnet"] * (10 - cj.UP_AFTER))
        self.begin(up="off")
        self.turn("read the offers", *(read(k) for k in range(1, 10)), say("Done."))
        self.assertEqual(set(self.models()), {"haiku"})

    def test_no_progress_ends_it(self):
        self.begin()
        with self.assertLogs("jarvis", "INFO"):
            out = self.turn("read the offers", *([read(1), read(2)] * 30))
        self.assertEqual(out.kind, "failed")
        self.assertIn("I got no further", out.text)
        self.assertEqual(self.n, 2 + cj.STALE_END)       # both once, then round and round
        self.assertIn(cb.LAST_WORD, self.claude.asked[-1]["messages"][-1]["content"][-1]["text"])

    def test_it_may_say_itself_what_it_has(self):
        self.begin()
        out = self.turn("read the offers", *([read(1)] * 8), say("I only found offer 1, it costs 10."))
        self.assertEqual((out.kind, out.text), ("said", "I only found offer 1, it costs 10."))


class TheForm(Base):
    """"Fill this form out for me": Haiku looked fourteen times and failed; the stronger model did it."""

    def form(self, **sw):
        self.begin(**sw)
        self.pc.pages["t0"] = "Internship form. Your name. Your college. Your phone."
        self.pc.elements["t0"] = [{"id": "e1", "label": "Your name", "role": "edit"}, {"id": "e2", "label": "Your college", "role": "edit"}]
        self.pc.pages["w2"] = "Resume. Asha Rao. Hill College."

    LOOKS = [[("look", {"what": "page", "next": ["fill"]})], [("elements", {"next": ["fill"]})], [("look", {"what": "page", "next": ["fill"]})],
             [("elements", {"next": ["fill"]})], [("look", {"what": "page", "next": ["fill"]})], [("elements", {"next": ["fill"]})]]

    def test_readings_that_bring_nothing_new_are_no_progress(self):
        self.form(up="sonnet")
        with self.assertLogs("jarvis", "INFO") as logs:
            out = self.turn("fill this form out for me", *self.LOOKS, [("fill", {"fields": [
                {"id": "e1", "value": "Asha Rao"}, {"id": "e2", "value": "Hill College"}]})])
        self.assertEqual(self.models()[:1], ["haiku"])
        first = self.models().index("sonnet")
        self.assertLessEqual(first, 1 + cj.STALE_UP + 1)
        self.assertIn(cb.NOTHING_NEW, "".join(b.get("text", "") for r in self.claude.asked for b in r["messages"][-1]["content"]))
        self.assertTrue(any("nothing new was read, the stronger model goes on" in x for x in logs.output))
        self.assertEqual((out.kind, self.pc.boxes.get("e1"), self.pc.boxes.get("e2")), ("done", "Asha Rao", "Hill College"))

    def test_and_with_it_off_the_model_stays(self):
        self.form(up="off")
        self.turn("fill this form out for me", *self.LOOKS, say("What is your name?"))
        self.assertEqual(set(self.models()), {"haiku"})

    def test_facts_about_him_are_looked_up(self):
        self.begin(prompt="short")
        self.assertIn("Facts about him that an order needs", self.conv.system[0]["text"])


class Progress(unittest.TestCase):
    def rounds(self, *steps):
        p = cj.Progress()
        out = []
        for name, args, done, reads in steps:
            p.saw(name, args, done, reads)
            out.append(p.round_over())
        return out, p.stale

    def test_what_counts_as_new(self):
        one, two = "Fee list. Total 4,500 due on Friday", "Hall booking. Rooms are free after noon"
        look = lambda text, ok=True, image=None: ("look", {"what": "page"}, Done(ok, text, image=image), True)   # noqa: E731
        self.assertEqual(self.rounds(look(one), look(one), look(two), look(one)), ([True, False, True, False], 1))
        self.assertEqual(self.rounds(look("Now 10:41:07, " + one), look("Now 10:42:55, " + one))[0], [True, False])     # the clock is no news
        self.assertEqual(self.rounds(look("No such page.", False), look("No such page.", False)), ([False, False], 2))
        long = " ".join(WORDS[:400])             # a long chat, scrolled up: a few more lines each time
        up = ("scroll", {"to": "top"}, Done(True, "Scrolled, and more of it loaded."), False)
        chat = [x for n in range(1, 7) for x in (up, look(" ".join(WORDS[400:400 + 6 * n]) + " " + long))]
        self.assertEqual(self.rounds(*chat)[0], [True, True, *[False, True] * 5])
        go = ("press_keys", {"keys": "pagedown"}, Done(True, "Pressed pagedown."), False)
        self.assertEqual(self.rounds(go, go, go), ([True, False, False], 2))
        pic = [look("A picture.", image=f"p{n}") for n in range(3)]          # a video: each picture differs, and nothing was done
        self.assertEqual(self.rounds(*pic)[0], [True, False, False])
        self.assertEqual(self.rounds(pic[0], go, pic[1])[0], [True, True, True])

    def test_notes_are_never_dropped_in_silence(self):
        notes = []
        self.assertTrue(cj.jot(notes, {"found": "x" * 5000}).ok)
        full = cj.jot(notes, {"found": "y" * 2000})
        self.assertFalse(full.ok)
        self.assertIn("full", full.text)
        self.assertEqual(notes, ["x" * 5000])
        self.assertTrue(cj.jot(notes, {"found": "short", "anew": True}).ok)
        self.assertEqual(notes, ["short"])


class InBetween(Base):
    """The Conversation alone: what a job does when it stands still and goes on."""

    def halted(self, at=5, *after):
        """A job that gives way before its `at`-th question."""
        looks, real = [], self.see.run           # (after the last thing that this round does)
        self.see.run = lambda *a, **k: (real(*a, **k), looks.append(1))[0]
        ui = Box(lambda: len(looks) >= at)
        out = self.turn("read the offers and write the cheapest into the sheet", *(read(k) for k in range(1, at + 1)), *after, ui=ui)
        self.assertEqual((out.kind, self.n), ("halted", at))
        return out.job, ui

    def test_a_short_one_never_stands_still(self):
        self.begin()
        out = self.turn("open paint and read the sheet", [opens("paint")[0:2], ("look", {"window": "w1", "next": []})], say("It is empty."), ui=Box(lambda: True))
        self.assertEqual((out.kind, self.n), ("said", 2))

    def test_it_writes_into_its_own_window(self):
        self.begin()
        job, ui = self.halted(5, [("switch", {"id": "t0"})], [("type_text", {"text": "Offer 1 costs 10"})])
        self.assertEqual(self.quick("open the budget", [("switch", {"id": "w2"})]).kind, "done")
        self.assertEqual(self.world.snapshot().front, "w2")
        self.assertEqual(self.conv.ledger.get(job.order).how, "being done now")
        # The step that goes into the window in front comes first here: t5 has to be there again, not Word.
        self.pc.elements["t5"] = [{"id": "e7", "label": "Your notes", "role": "edit"}]
        self.claude.replies = [[("type_text", {"text": "Offer 1 costs 10"})]]
        out = self.conv.resume(job, Box(), threading.Event())
        self.assertEqual((out.kind, [t["in"] for t in self.pc.typed]), ("done", ["t5"]), out.text)
        now = self.claude.asked[5 + 1]["messages"][-1]["content"][-1]["text"]
        self.assertIn("In front now: w2; you worked in t5", now)
        self.assertRegex(now, r"open the budget.*done")

    def test_when_its_window_is_gone_the_step_is_not_done_elsewhere(self):
        self.begin()
        job, _ = self.halted(5)
        self.quick("close offer 5 and open the budget", [("close", {"ids": ["t5"]}), ("switch", {"id": "w2"})])
        self.claude.replies = [[("type_text", {"text": "Offer 1 costs 10"})], say("Offer 5 is closed.")]
        out = self.conv.resume(job, Box(), threading.Event())
        self.assertEqual((out.kind, self.pc.typed), ("said", []))
        self.assertIn("could not be brought back", self.text_of())

    def test_what_he_adds_joins_it(self):
        self.begin()
        job, ui = self.halted(5)
        self.assertTrue(job.add(Said("also check the prices of the blue ones"), "his task"))
        self.claude.replies = [read(6), say("Offer 1.")]
        ui.want = lambda: False
        out = self.conv.resume(job, ui, threading.Event())
        self.assertEqual((out.kind, ui.got), ("said", ["his task"]))
        self.assertIn('He says now, to this same request: \\"also check the prices of the blue ones\\"', self.text_of(5))
        self.assertIn("blue ones", str(out.his))
        self.assertFalse(job.add(Said("and the red ones")))              # it is over: an order of its own
        self.assertIn("blue ones", self.conv.ledger.get(job.order).said)

    def test_words_that_come_at_its_last_step_are_not_lost(self):
        self.begin()
        ui = Box()
        real = ui.before

        def before(name, args):
            if name == "volume":
                job.add(Said("and close Word"))
            return real(name, args)
        ui.before = before
        ui.began = lambda j: globals().__setitem__("job", j)
        out = self.turn("make it quieter", [("volume", {"level": 20})], [("close", {"ids": ["w2"]})], ui=ui)
        self.assertEqual((out.kind, self.n), ("done", 3))        # the third: was that all?
        self.assertIsNone(self.world.snapshot().get("w2"))

    def test_an_allowed_with_the_added_words_reaches_nothing_of_before(self):
        said = Said("write to her", at=5.0)
        said.allowed = said.gave = False
        new = cj.joined(said, Said("allowed, and the prices too", allowed=True, gave=True))
        self.assertFalse(new.allowed or new.gave)
        self.assertEqual((str(new), new.at), ("write to her. allowed, and the prices too", 5.0))

    def test_stopped_where_it_stands(self):
        self.begin()
        job, _ = self.halted(5)
        out = self.conv.let_go(job)
        self.assertEqual(out.kind, "stopped")
        self.assertIsNone(self.conv.let_go(job))
        self.assertEqual(self.conv.resume(job, Box()).kind, "stopped")   # nothing of it runs again
        self.assertEqual(self.n, 5)
        self.assertEqual(self.conv.ledger.get(job.order).how, "cut short")
        self.assertEqual((self.conv._active, self.conv._jobs), ({}, {}))

    def test_what_is_done_and_what_is_left(self):
        self.begin()
        job, _ = self.halted(5)
        job.notes.append("Offer 1 is 10")
        self.quick("what have you done so far, what is left?", say("Five of forty."))
        asked = self.claude.asked[5]["messages"][-1]["content"][-1]["text"]
        orders = asked[asked.index("<orders>"):asked.index("</orders>")]
        self.assertIn("being done now", orders)
        self.assertIn("Offer 1 is 10", orders)
        self.assertIn("a long job of his, which stands still", asked)

    def test_it_waits_and_others_run(self):
        class Watch(Marks):
            def specs(self):
                return [{"name": "stand_by", "description": "waits", "input_schema": {"type": "object", "properties": {}}}]

            def run(self, name, args, said, cancel=None):
                return Done(True, "", need="wait", wait=lambda stop: "The download is over.")
        patch = mock.patch.dict(cb.gate.TOOLS, {"stand_by": cb.gate.HARMLESS})
        patch.start()
        self.addCleanup(patch.stop)
        self.begin(extra=[Watch()])
        out = self.turn("when the download is over open paint", [("stand_by", {}), *[opens("paint")]], [opens("paint")], ui=Box())
        self.assertEqual((out.kind, self.n, self.there("paint")), ("halted", 1, False))
        self.assertTrue(out.job.asleep)
        self.quick("open the calculator", [opens("calculator")])
        out.job.line = out.job.wait(threading.Event())
        end = self.conv.resume(out.job, Box(), threading.Event())
        self.assertEqual((end.kind, self.there("paint")), ("done", True))
        self.assertIn("The download is over.", self.text_of())
        # Nobody there to stand still for: it blocks where it is.
        self.assertEqual(self.turn("when it is over open notepad", [("stand_by", {})], [opens("notepad")]).kind, "done")

    def there(self, word):
        return any(word in w.title.lower() for w in self.world.snapshot().windows)



class ThePaidCheck(unittest.TestCase):
    """scripts/control_talk_check.py lets a long job stand still for the order in between, as his PC does."""

    def test_it_takes_turns_too(self):
        class Wire(Script):
            def send(self, req, emit, stopped):
                said = [b["text"] for m in req["messages"] if m["role"] == "user" for b in m["content"] if b["type"] == "text"]
                done = sum(m["role"] == "assistant" for m in req["messages"])
                self.replies = [[("switch", {"id": "w2"})] if any(t.startswith("bring up the budget") for t in said) else
                                read(done + 1) if done < 8 else say("Offer 1 is the cheapest.")]
                return super().send(req, emit, stopped)
        talk = check.Talk(scene(), Wire(), 0.6, 0.1)
        job = talk.start("read the first eight offers and tell me the cheapest", slow=True, after=9)
        self.assertTrue(job["slow"].started.wait(WAIT))
        quick = talk.start("bring up the budget", over=job)
        quick["thread"].join(WAIT)
        job["thread"].join(WAIT)
        self.assertEqual((job["error"], quick["error"]), (None, None))
        self.assertLess(quick["end"], job["end"])
        self.assertEqual((quick["out"].kind, job["out"].kind, len(job["tools"])), ("done", "said", 16))


class TheShortOnesCostAsBefore(Base):
    def test_as_many_questions_as_ever(self):
        self.begin()
        for words, n, *replies in (
                ("open paint", 1, [want(("open", "Paint")), opens("paint")]),
                ("what does offer 3 cost", 2, [want(("told", "the price")), *read(3)], say("It costs 30.")),
                ("make it quieter and open the calculator", 1, [want(("volume", "20"), ("open", "Calculator")), ("volume", {"level": 20}), opens("calculator")])):
            out = self.turn(words, *replies)
            self.assertEqual((self.n, out.kind != "failed"), (n, True), words)
            self.assertNotIn("sonnet", self.models()[-n:])


class HeSpeaksMeanwhile(TalkBase):
    """The whole of control mode, with his voice made up."""
    JOB = "go through all the offers and put the cheapest into the sheet"

    @property
    def scene(self):
        return scene()

    def setUp(self):
        super().setUp()
        self.lis.voice.cfg, self.lis.voice.enrolled = {"enabled": False}, False

    def job(self, words=None, pages=12, first=1, hold=4):
        """A job of so many pages. It reaches question `hold` and then waits for the event it gives back."""
        words, box = words or self.JOB, {"n": 0}
        here, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def step(req):
            box["n"] += 1
            if box["n"] == hold:
                here.set()
                go.wait(WAIT)
            if box["n"] <= pages:
                return read(first + box["n"] - 1)
            return [("switch", {"id": "t0"}), ("type_text", {"text": "Offer 1 costs 10"})] if box["n"] == pages + 1 else say("It is in the sheet.")
        self.claude.replies[words] = [step]
        self.say(words, settle=False)
        self.assertTrue(here.wait(WAIT))
        return box, go

    def rows(self):
        return [(r["heard"], r["outcome"]) for r in self.log_rows() if "tool" in r and r["tool"] != "control_mode"]

    def all_over(self):
        c = self.app.control
        self.until(lambda: not c.session.runs() and c.running is None and not self.app._busy.locked(), "all of it")

    def test_a_quick_one_is_done_before_the_job_goes_on(self):
        self.begin()
        box, go = self.job()
        seen = []
        self.claude.replies["bring up the budget"] = [lambda req: (seen.append(box["n"]), [("switch", {"id": "w2"})])[1]]
        self.say("bring up the budget", settle=False)
        self.until(lambda: seen, "the question about the quick one")
        go.set()
        self.until(lambda: self.world.snapshot().front == "w2" or box["n"] > 4, "the quick one")
        self.all_over()
        self.assertEqual(box["n"], 14)                   # and the job came to its end
        self.assertEqual([t["in"] for t in self.fake.typed], ["t0"])
        self.assertEqual([w for w, _ in self.rows()], ["bring up the budget", self.JOB])     # the quick one was over first
        self.assertTrue([o for _, o in self.rows()] == ["done", "answered (9 words)"], self.rows())
        asked = [r["messages"][-1]["content"][-1]["text"] for r in self.claude.requests]
        self.assertTrue(any("Another order of his was done in between" in t for t in asked))

    def test_it_joins_when_it_belongs_to_the_job(self):
        self.begin()
        box, go = self.job()
        self.claude.replies["also look at the blue one"] = [[("join_running", {})]]
        self.say("also look at the blue one", settle=False)
        self.until(lambda: not self.app.control.session.waiting, "the words to join")
        go.set()
        self.all_over()
        texts = json.dumps(self.claude.requests[-1]["messages"])
        self.assertIn("He says now, to this same request", texts)
        self.assertEqual([w for w, _ in self.rows()], [self.JOB])
        self.assertEqual(self.claude.replies["also look at the blue one"], [[("join_running", {})]])

    def test_terminate_while_it_stands_still(self):
        self.begin()
        inside, hold, real = threading.Event(), threading.Event(), self.world.run
        self.addCleanup(hold.set)

        def slow(name, args, *a, **k):
            if args.get("id") == "w2":
                inside.set()
                hold.wait(WAIT)
                if a[1].is_set():
                    return Done(False, "Stopped.")
            return real(name, args, *a, **k)
        self.world.run = slow
        box, go = self.job()
        self.claude.replies["bring up the budget"] = [[("switch", {"id": "w2"})]]
        self.say("bring up the budget", settle=False)
        self.until(lambda: self.app.control.session.jobs, "the job to stand still")      # it was waiting for Claude: at once
        go.set()
        self.assertTrue(inside.wait(WAIT))
        self.say("terminate", settle=False)
        self.until(lambda: not self.app.control.session.runs(), "the stop")
        hold.set()
        self.all_over()
        n = box["n"]
        time.sleep(0.3)
        self.assertEqual((box["n"], self.fake.typed, self.world.snapshot().front), (n, [], "w1"))
        self.assertEqual(self.app.control._runs, {})
        self.assertEqual(self.talk.conv._jobs, {})

    def test_terminate_while_it_is_asked_and_while_it_acts(self):
        self.begin()
        box, go = self.job()
        self.say("terminate", settle=False)
        self.until(lambda: not self.app.control.session.runs(), "the stop")
        go.set()
        self.all_over()
        self.assertEqual((box["n"], self.fake.typed), (4, []))
        self.assertEqual(self.app.control._runs, {})

    def test_two_long_ones_take_turns_and_only_one_is_stopped(self):
        with mock.patch.object(cj, "SLICE_S", 0.05):
            self.begin()
            one, go1 = self.job(pages=30, hold=4)
            second = "compare the hotels of the second list with each other"
            box = {"n": 0}

            def step(req):
                box["n"] += 1
                time.sleep(0.02)
                return read(PAGES - box["n"]) if box["n"] < 30 else say("The hotels are the same.")
            self.claude.replies[second] = [step]
            self.say(second, settle=False)
            go1.set()
            self.until(lambda: box["n"] > 5 and one["n"] > 8, "both under way")
            self.say("stop the hotels one", settle=False)
            self.until(lambda: not any("hotels" in t.words for t in self.app.control.session._under_way()), "its end")
            stopped = box["n"]
            self.all_over()
            self.assertLessEqual(box["n"], stopped + 1)
            self.assertEqual((one["n"], [t["in"] for t in self.fake.typed]), (32, ["t0"]))

    def test_claude_hears_which_of_two_is_to_end(self):
        """No word of the job in what he says: Claude gives its number, and the other one goes on."""
        with mock.patch.object(cj, "SLICE_S", 0.05):
            self.begin()
            one, go1 = self.job(pages=36)
            second, n = "compare the hotels of the second list with each other", [0]

            def step(req):
                n[0] += 1
                time.sleep(0.02)
                return read(PAGES - n[0]) if n[0] < 36 else say("The hotels are the same.")
            self.claude.replies[second] = [step]
            self.say(second, settle=False)
            go1.set()
            self.until(lambda: n[0] > 5 and one["n"] > 6, "both under way")
            number = next(t.job.order for t in self.app.control.session._under_way() if "hotels" in t.words)
            self.claude.replies["that trip is off so skip it"] = [[("stop_running", {"order": number})]]
            self.say("that trip is off so skip it", settle=False)
            self.until(lambda: not any("hotels" in t.words for t in self.app.control.session._under_way()), "its end")
            self.all_over()
            self.assertEqual([t["in"] for t in self.fake.typed], ["t0"])
            self.assertLess(n[0], 36)

    def waits(self, line):
        """A tool that waits until the test sets the event it gives back."""
        come = threading.Event()

        def until(stop):
            while not (come.wait(0.01) or stop.is_set()):
                pass
            return line
        real = self.world.run
        self.world.run = lambda name, args, *a, **k: Done(True, "", need="wait", wait=until) if args.get("id") == "t40" else \
            real(name, args, *a, **k)
        return come

    def test_one_that_waits_holds_up_nobody(self):
        self.begin()
        come = self.waits("The download is over.")
        words = "when the download is over bring up the first offer"
        self.claude.replies[words] = [[("switch", {"id": "t40"})], [("switch", {"id": "t1"})]]
        self.say(words, settle=False)
        self.until(lambda: self.app.control.session.jobs, "the wait")
        self.claude.replies["bring up the budget"] = [[("switch", {"id": "w2"})]]
        self.say("bring up the budget", settle=False)
        self.until(lambda: self.world.snapshot().front == "w2", "the other one")
        self.until(lambda: self.app.control.running is None, "its end")
        come.set()
        self.all_over()
        self.assertEqual(self.world.snapshot().showing, "t1")
        self.assertIn("The download is over.", json.dumps(self.claude.requests[-1]["messages"]))
        self.assertEqual(self.rows(), [("bring up the budget", "done"), (words, "done")])

    def test_a_stop_ends_a_wait(self):
        for stop in ("terminate", "achha chhodo, stop watching it, I'll see myself"):
            with self.subTest(stop):
                self.begin()
                self.waits("Never.")
                words = "when the download is over bring up the first offer"
                self.claude.replies[words] = [[("switch", {"id": "t40"})], [("switch", {"id": "t1"})]]
                before = len(self.claude.requests)
                self.say(words, settle=False)
                self.until(lambda: self.app.control.session.jobs, "the wait")
                self.say(stop, settle=False)
                self.all_over()
                self.until(lambda: not self.app.control._runs, "its end")
                self.until(lambda: not any(t.name == "control-waits" for t in threading.enumerate()), "the end of its thread")
                self.until(lambda: self.rows()[-1:] == [(words, "stopped")], "its row")
                self.assertEqual((self.world.snapshot().showing, len(self.claude.requests) - before), ("t0", 1))

    def test_claude_stops_answering_in_the_middle(self):
        self.begin()
        self.job(pages=40)
        self.claude.replies["bring up the budget"] = [[("switch", {"id": "w2"})]]
        self.say("bring up the budget", settle=False)
        self.until(lambda: ("bring up the budget", "done") in self.rows(), "the quick one")
        self.claude.down = True
        self.all_over()
        self.assertEqual(self.app.control._runs, {})
        self.assertEqual(self.brain_calls, [])           # the old path doesn't begin it all over again
        self.assertEqual(self.fake.typed, [])

    def test_a_beside_step_never_acts_at_the_same_moment(self):
        """A run beside the job that wants the windows waits for its turn, and the job gives way to it."""
        self.begin()
        box, go = self.job()
        c = self.app.control
        side = object()
        self.assertTrue(c.side_waits(side))
        go.set()
        self.until(lambda: c.running is None, "the job to give way")
        self.until(lambda: not c.side_waits(side), "the windows")
        n = box["n"]
        time.sleep(0.2)
        self.assertEqual((box["n"], c.running), (n, None))
        c.side_done(side)
        self.all_over()
        self.assertEqual([t["in"] for t in self.fake.typed], ["t0"])


class TheQueue(unittest.TestCase):
    """control_mode.Session by itself."""

    def setUp(self):
        self.s = cm.Session(lambda t: None, lambda t: False)
        self.s.on = True

    def task(self, words, job=True):
        t = self.s._task(words, cm.Request(key=("words", words), window="?"), cm.Heard(words, 1.0, 2.0))
        self.s.waiting.append(t)
        if job:
            self.assertIs(self.s.next(), t)
            t.job = cj.Job(t.id, words)
        return t

    def test_four_take_turns_and_the_fifth_waits(self):
        jobs = []
        for n in range(5):
            jobs.append(self.task(f"job {n}"))
            self.assertTrue(self.s.halt(jobs[-1].gen))
        got = []
        for _ in range(8):
            t = self.s.next()
            got.append(jobs.index(t))
            self.s.halt(t.gen)
        self.assertEqual(got, [0, 1, 2, 3, 0, 1, 2, 3])
        self.s.next()
        self.s.finish(jobs[0].gen, 3.0)
        self.assertEqual({jobs.index(self.turn()) for _ in range(6)}, {1, 2, 3, 4})

    def turn(self):
        t = self.s.next()
        self.s.halt(t.gen)
        return t

    def test_a_new_order_goes_first_and_one_that_waits_holds_up_nothing(self):
        a = self.task("job a")
        a.job.wait = lambda stop: ""
        self.s.halt(a.gen)
        self.assertIsNone(self.s.next())
        self.assertFalse(self.s.idle())                  # "exit" behind it waits for it
        b = self.task("close it", job=False)
        self.assertEqual(self.s.wake(a.gen, "It came.")[0].what, "run")
        self.assertIs(self.s.next(), b)
        self.s.finish(b.gen, 3.0)
        self.assertIs(self.s.next(), a)

    def test_when_it_gives_way(self):
        a, now = self.task("job a"), time.monotonic()
        self.assertFalse(self.s.gives_way(a.gen, now))
        b = self.task("close it", job=False)
        self.assertFalse(self.s.gives_way(a.gen, now))   # maybe it belongs to the job, or needs no window
        b.sorted = True
        self.assertTrue(self.s.gives_way(a.gen, now))
        self.s.asked("Which one?", now)
        self.assertFalse(self.s.gives_way(a.gen, now))

    def test_every_way_to_stop_ends_all_of_them(self):
        for words in ("terminate", "stop", "cancel everything"):
            self.setUp()
            a = self.task("job a")
            self.s.halt(a.gen)
            b = self.task("job b")
            do = self.s.hear(cm.Heard(words, 5.0, 6.0, uid=9))
            self.assertEqual({d.gen for d in do if d.what == "cancel"}, {a.gen, b.gen}, words)
            self.assertFalse(self.s.runs(), words)

    def test_what_he_paused_goes_on_with_his_continue(self):
        a = self.task("job a")
        a.state = "paused"
        self.s.halt(a.gen)
        self.assertIsNone(self.s.next())
        self.s.hear(cm.Heard("continue", 5.0, 6.0, uid=9))
        self.assertIs(self.s.next(), a)


if __name__ == "__main__":
    unittest.main()
