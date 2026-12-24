"""Control mode, 22 Dec 2026, evening: three faults of the practice run (rp6), each with the very calls the model
made and other shapes of the same step, played on the made-up PC of tests/fake_world.py. Fakes only."""
import copy
import unittest

from scripts import control_talk_check as check


class Played(check.FileWire):
    """Claude's calls as they are written down here."""

    def __init__(self):
        self.steps, self.n, self.reqs = [], 0, []

    def send(self, req, emit, stopped):
        self.n += 1
        self.reqs.append(req)
        for i, (name, args) in enumerate(self.steps.pop(0) if self.steps else [("say", {"text": "Done."})]):
            emit(check._call(name, args, self.n * 100 + i))
        return "tool_use", None, ""


def types(text, mode=None, id=None):
    return "type_text", {k: v for k, v in {"id": id, "text": text, "mode": mode}.items() if v}


def click(id="e2", **more):
    return "click", {"id": id, **more}


UNDO, AGAIN = ("undo", {}), ("look_again", {})


def web(title, site, text, *items):
    return {"windows": [{"id": "w1", "exe": "brave.exe", "title": title, "front": True}],
            "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": site, "title": title, "showing": True}],
            "pages": {"t1": text}, "elements": {"t1": [
                {"id": f"e{n}", "label": label, "role": role} for n, (label, role) in enumerate(items, 1)]}}


class Shapes(unittest.TestCase):
    def play(self, world, *turns):
        """turns: (his words, the replies of Claude ...). Gives the last outcome."""
        wire = Played()
        self.talk = check.Talk(copy.deepcopy(world), wire)
        for say, *steps in turns:
            wire.steps = [list(s) for s in steps]
            task = self.talk.start(say)
            task["thread"].join()
            if task["error"]:
                raise task["error"]
        self.reqs = wire.reqs
        self.boxes, self.clicked = dict(self.talk.pc.boxes), str(self.talk.pc.clicked)
        return task["out"]


class SubmitsIt(Shapes):
    WORLD = web("Mess feedback - Hostel Nine", "hostelnine.example", "Mess feedback\nTell us in one line.",
                ("Your feedback", "edit"), ("Submit", "button"))
    HIS = "write the dal was cold twice this week in the feedback and submit it, allowed"
    TEXT = "The dal was cold twice this week."
    READ = [("elements", {"next": ["type_text", "click"]})]

    def test_his_allowed_is_for_the_submit(self):
        text, low = self.TEXT, "the dal was cold twice this week"
        for name, steps in {
                "one reply": ([types(text, "replace", "e1"), click(how="press")],),
                "a look between": ([types(text, "replace", "e1"), AGAIN], [click(how="press")]),
                "read again between": ([types(text, "replace", "e1"), *self.READ], [click()]),
                "add": ([types(text, "add", "e1"), click()],), "no mode, small letters": ([types(low, None, "e1"), click()],),
                "no id": ([click("e1"), types(low, "add"), click()],),
                "put right first": ([types("The dal was cold.", "replace", "e1"), types(text, "replace", "e1"), click()],),
                "as a form": ([("fill", {"fields": [{"id": "e1", "value": text}]}), click()],)}.items():
            with self.subTest(name):
                out = self.play(self.WORLD, (self.HIS, self.READ, *steps))
                self.assertEqual(out.kind, "done", out.text)
                self.assertIn("e2", self.clicked)

    def test_other_words_or_no_allowed_ask(self):
        for his, text in ((self.HIS, "The dal was fine this week."), (self.HIS[:-9], self.TEXT)):
            with self.subTest(his, text=text):
                out = self.play(self.WORLD, (his, self.READ, [types(text, "replace", "e1"), click()]))
                self.assertEqual((out.kind, "e2" in self.clicked), ("confirm", False), out.text)
                self.assertIn('"Submit"', out.text)


class PutsRight(Shapes):
    FIRST = "Dear sir, I will miss the Tuesday lab because of a dentist visit"
    THEN = (("Tuesday kahan se, Wednesday hai lab", FIRST.replace("Tuesday", "Wednesday")),
            ("itna lamba kyun, ek chhoti line bana", "Dear sir, I will miss the Wednesday lab (dentist visit)."))
    WAYS = {"undo and add": lambda t, i: ([UNDO, types(t, "add", i)],), "undo, then add": lambda t, i: ([UNDO, AGAIN], [types(t, "add", i)]),
            "undo, no mode": lambda t, i: ([UNDO, types(t, None, i)],), "undo and replace": lambda t, i: ([UNDO, types(t, "replace", i)],),
            "replace": lambda t, i: ([types(t, "replace", i)],), "rewrite": lambda t, i: ([("rewrite", {"text": t})],),
            "read first, told how": lambda t, i: ([("look", {"next": ["type_text"]})], [UNDO, types(t, "add", i)], [("rewrite", {"text": t})])}

    def worlds(self):
        for exe, title in (("winword.exe", "Document1 - Word"), ("notepad.exe", "Untitled - Notepad")):
            yield exe, {"windows": [{"id": "w1", "exe": exe, "title": title, "front": True}]}, None
        yield "a form", SubmitsIt.WORLD, "e1"

    def test_twice_in_a_row(self):
        for where, world, at in self.worlds():
            for way, make in self.WAYS.items():
                with self.subTest(where, way=way):
                    read = [] if at is None else [SubmitsIt.READ]
                    out = self.play(world, ("likh yahan, " + self.FIRST, *read, [types(self.FIRST, "add", at)]),
                                    *((his, *make(new, at)) for his, new in self.THEN))
                    self.assertEqual((out.kind, list(self.boxes.values())), ("done", [self.THEN[-1][1]]), out.text)

    def test_other_words_ask_and_the_old_text_stands(self):
        for where, world, at in self.worlds():
            with self.subTest(where):
                read = [] if at is None else [SubmitsIt.READ]
                out = self.play(world, ("likh yahan, " + self.FIRST, *read, [types(self.FIRST, "add", at)]),
                                ("what's the time?", [UNDO, types("Pay Ramesh 500 now", "add", at)]))
                self.assertNotEqual(out.kind, "done", out.text)
                self.assertEqual(list(self.boxes.values()), [self.FIRST])


class NamesIt(Shapes):
    WORLD = web("Quick check - Parcelvue", "parcelvue.example", "Quick check\nEnter the code we sent to your mobile.",
                ("Verification code", "edit"), ("Verify", "button"), ("I have another number", "link"))
    NEXT = "done typing, chalo next"
    READ = [("elements", {"next": []})]

    def test_every_question_says_what_it_is_about(self):
        code = ("cursor us code wale box mein rakh, I'll type it myself", [("elements", {"match": "code"})], [click("e1")])
        for step, name in ((click(), "Verify"), (click("e3"), "I have another number"), (click(how="press"), "Verify"),
                           (click(how="double"), "Verify"), (("slide", {"id": "e2", "to": 3}), "Verify"),
                           (("press_keys", {"keys": "enter"}), "enter")):
            for before in ((), (code,)):
                with self.subTest(step, before=bool(before)):
                    out = self.play(self.WORLD, *before, (self.NEXT, self.READ, [step]))
                    self.assertEqual(out.kind, "confirm", out.text)
                    self.assertIn(name.lower(), out.text.lower())

    def test_also_when_the_part_has_no_words_for_it(self):
        """The core's own line, from what Claude was shown."""
        for step, name in ((click(), 'Click "Verify"'), (click("e3"), 'Click "I have another number"')):
            with self.subTest(name):
                wire = Played()
                talk = check.Talk(copy.deepcopy(self.WORLD), wire)
                talk.conv.owner["click"].unnamed = lambda *a, **k: (False, "", None)
                wire.steps = [self.READ, [step]]
                task = talk.start(self.NEXT)
                task["thread"].join()
                self.assertEqual((task["out"].kind, task["out"].text), ("confirm", name))

    def test_what_nobody_can_name_goes_back_to_claude(self):
        for step in (click("e77"), ("rename_file", {"path": "f9", "name": "x"}), ("slide", {"id": "e77", "to": 2})):
            with self.subTest(step):
                out = self.play(self.WORLD, (self.NEXT, self.READ, [step]))
                self.assertNotEqual(out.kind, "confirm", out.text)
                self.assertIn("nobody can tell what that is", str(self.reqs[-1]["messages"][-1]))


if __name__ == "__main__":
    unittest.main()
