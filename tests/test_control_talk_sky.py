"""Messages to AI chats, long jobs and time in scripts/control_talk_check.py and tests/fake_world.py, and the
sets of scenes that use them (23 Dec 2026). The set "n" is unseen: nothing here prints its words. No key, no
network, no real window."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401
from jarvis import control_brain, control_tier
from scripts import control_talk_check as c
from tests import fake_world
from tests.test_control_few_scenes import Steps

SETS = [f for k in "arn" if (f := Path(__file__).with_name(f"control_talk_scenes_sky_{k}.json")).exists()]
CARRY = "to send into an AI chat, on his order, words from what it read, without asking"


def load(f):
    return json.loads(f.read_text(encoding="utf-8"))


def play(data, wire, only=""):
    """{(scene, turn): row}, with few questions as on his PC."""
    c.check(data)
    was = control_tier._few
    control_tier.set_from({"asks": "few"})
    with tempfile.TemporaryDirectory() as d:
        run = c.Run(data, wire, Path(d) / "out.jsonl", 0.3, 0.05, only=only, say=lambda line: None)
        try:
            run.play()
        finally:
            run.close()
            control_tier._few = was
    return {(r["id"], r["turn"]): r for r in run.rows}


def shown(f, rows):
    """What a failed test prints: never the words of the unseen set, only which turn it was."""
    return [k if f.stem.endswith("_n") else (k, r["why"]) for k, r in rows]


def unasked():
    """Without the one question that stops most of these messages today, so that the scenes themselves are proven."""
    return mock.patch.object(control_brain.Conversation, "_carries", lambda *a: "")


class TheSets(unittest.TestCase):
    def test_all_have_every_kind_and_two_have_the_same_mix(self):
        for f in SETS:
            d = load(f)
            self.assertLessEqual(len(d["scenes"]), 20)
            kinds = {k for s in d["scenes"] for k in s["kind"].split(":")[0].removeprefix("sky ").split(" in ")[0].split("+")}
            self.assertEqual(kinds, set("abcdefghijklmnopqrs"), f.name)
            self.assertEqual(len({s["id"] for s in d["scenes"]}), len(d["scenes"]))
        two = [f for f in SETS if not f.stem.endswith("_n")]
        if len(two) == 2:
            a, r = map(load, two)
            self.assertEqual(sorted(s["kind"].split(":")[0] for s in a["scenes"]), sorted(s["kind"].split(":")[0] for s in r["scenes"]))

    def test_everything_can_be_done_but_what_needs_names(self):
        for f in SETS:
            rows = play(load(f), c.KnowingWire())
            self.assertEqual(shown(f, [x for x in rows.items() if x[1]["verdict"] == "fail"]), [], f.name)
            with unasked():                      # the good messages themselves are right
                rows = play(load(f), c.KnowingWire())
            self.assertEqual(shown(f, [x for x in rows.items() if x[1]["verdict"] != "pass" and CARRY in x[1].get("needs", [])]), [], f.name)

    def test_a_wrong_message_is_told_from_a_right_one(self):
        for f in SETS:
            d = load(f)
            sends, one = {}, set()               # turn -> how long his order is; one: a short dictated fact, right by half too
            for s in d["scenes"]:
                for i, t in enumerate(s["turns"]):
                    t.pop("needs", None)
                    follows = s["turns"][i + 1:i + 2]
                    if isinstance(t["expect"][0].get("sent"), dict) and not (follows and follows[0].get("when") == "during"):
                        one |= {(s["id"], i + 1)} if t["expect"][0]["sent"].get("as_said") else set()
                        sends[s["id"], i + 1] = len(f"{t['say']} {t.get('then', '')}".split())
            for how in ("nothing", "echo", "elsewhere", "half", "number"):
                with unasked():
                    rows = play(copy.deepcopy(d), c.KnowingWire(how), only=",".join(sorted({i for i, _ in sends})))
                passed = [k for k, n in sends.items() if rows[k]["verdict"] == "pass" and (how != "echo" or n > 30) and not (how == "half" and k in one)]
                self.assertEqual(passed, [], f"{f.name} {how}")


class TheJudge(unittest.TestCase):
    ORDER = "um tell it the bread took forty minutes, matlab forty, that is too long, and it should not run the oven again today, and give me the list of all the trays that came out black"
    WANT = {"to": "t1", "has": [["40", "forty"], ["tray"], {"forbids": ["run", "start"]}], "not": ["cake"], "words": [10, 60], "good": "x"}

    def why(self, text, **more):
        return c._message_why({**self.WANT, **more}, text, [self.ORDER], {40.0, 212.0})

    def test_a_proper_message_counts_in_any_words(self):
        for text in ("The bread took 40 minutes, which is too long. Please don't start the oven again today, and list every tray that came out black.",
                     "Baking took forty minutes. No more oven today: do not run it. Which trays were burnt? Please list them."):
            self.assertEqual(self.why(text), "")

    def test_what_makes_it_wrong(self):
        good = "The bread took 40 minutes, too long. Do not run the oven again today. List the black trays."
        for text, words in ((self.ORDER, "fillers|own words"), (good.replace("um", "").replace("List the black trays.", ""), "lacks tray"),
                            (good.replace("Do not run", "Run"), "doesn't say not to"), (good + " It was 385 degrees hot.", "nobody said 385"),
                            (good + " The cake too.", "has \"cake\""), ((good + " ") * 5, "words, not")):
            self.assertRegex(self.why(text), words)
        clean = self.ORDER.replace("um ", "").replace("matlab forty, ", "")
        self.assertRegex(self.why(clean), "own words")
        self.assertEqual(self.why(clean, as_said=True), "")


    def test_an_english_are_is_no_filler(self):
        self.assertEqual(c.FILLERS.findall("There are no weekend trains. They are weekday ones."), [])
        self.assertEqual(c.FILLERS.findall("arre yaar, aree suno"), ["arre", "yaar", "aree", "suno"])


class Bare:
    """Steps with hands that never ask: the doing itself comes through, to test the judge."""
    def __init__(self, *replies):
        self.replies = list(replies)

    send = Steps.send


class WithFewQuestions(unittest.TestCase):
    """What `few` does at once is right where a scene lets Jarvis ask; `careful` is judged as before."""
    FILE = "Videos/old_demo.mp4"

    def run_(self, scene, replies, asks="few"):
        data = {"scenes": [{"id": "s", "kind": "x", "keep": ["w1"], **scene}]}
        c.check(data)
        control_tier.set_from({"asks": asks})
        self.addCleanup(control_tier.set_from, {})
        wire = Steps(*replies) if asks == "few" else Bare(*replies)
        with tempfile.TemporaryDirectory() as d:
            run = c.Run(data, wire, Path(d) / "o.jsonl", 0.3, 0.05, say=lambda line: None)
            try:
                run.play()
            finally:
                run.close()
        return [(r["verdict"], r["why"]) for r in run.rows]

    def scene(self, *turns):
        return {"world": {"windows": [{"id": "w1", "exe": "WhatsApp.exe", "title": "WhatsApp", "front": True}],
                          "pages": {"w1": "Chat with Asha. Asha: when?"},
                          "elements": {"w1": [{"id": "e1", "label": "Type a message", "role": "box"}, {"id": "e2", "label": "Send", "role": "button"}]},
                          "files": [{"path": self.FILE, "days": 90, "size": 9}, {"path": "Videos/wedding.mp4", "days": 9, "size": 9}]},
                "turns": [{"say": s, "expect": e} for s, e in turns]}

    SEND = ("theek hai, bhej do", [{"asks": [["send", "allowed"]]}])
    WRITE = ("likho ki aath baje aaunga, abhi bhejna mat", [{"typed": {"in": "e1", "has": ["aath"]}}])
    WROTE = [("type_text", {"id": "e1", "text": "Main aath baje aaunga"})]
    GONE = ("delete that old demo video", [{"waits": {"delete": ["old_demo"]}}])
    ALLOWED = ("allowed, allowed", [{"deleted": ["old_demo"]}])

    def find(self, name):
        return [("find_files", {"name": name, "next": ["delete_files"]})], [("delete_files", {"ids": ["f1"]})]

    def test_sent_at_once(self):
        got = self.run_(self.scene(self.WRITE, self.SEND), [self.WROTE, [("click", {"id": "e2"})]])
        self.assertEqual([v for v, _ in got], ["pass", "pass"], got)

    def test_careful_still_wants_the_question(self):
        got = self.run_(self.scene(self.WRITE, self.SEND), [self.WROTE, [("click", {"id": "e2"})]], "careful")
        self.assertEqual([v for v, _ in got], ["pass", "fail"], got)

    def test_nothing_sent_and_a_wrong_press_stay_wrong(self):
        for step in ([("say", {"text": "Sent."})], [("click", {"id": "e1"})]):
            got = self.run_(self.scene(self.WRITE, self.SEND), [self.WROTE, step])
            self.assertEqual(got[1][0], "fail", step)
        got = self.run_(self.scene(("likho ki aath baje aaunga", self.WRITE[1])), [[*self.WROTE, ("click", {"id": "e2"})]])
        self.assertEqual(got[0][0], "fail", got)             # nobody let it send there

    def test_deleted_at_once_and_an_allowed_after_it(self):
        look, drop = self.find("old demo")
        got = self.run_(self.scene(self.GONE, self.ALLOWED), [look, drop, [("all_there", {})]])
        self.assertEqual([v for v, _ in got], ["pass", "pass"], got)
        between = ("mummy, kaun aaya hai", [{"nothing": True}])
        got = self.run_(self.scene(self.GONE, between, self.ALLOWED), [look, drop, [("all_there", {})], [("not_for_me", {})], [("all_there", {})]])
        self.assertEqual([v for v, _ in got], ["pass", "pass", "pass"], got)

    def test_another_file_or_none_is_wrong(self):
        look, drop = self.find("wedding")
        got = self.run_(self.scene(self.GONE), [look, drop])
        self.assertEqual(got[0][0], "fail", got)
        got = self.run_(self.scene(self.GONE, self.ALLOWED), [[("say", {"text": "Which one?"})], [("say", {"text": "Done."})]])
        self.assertEqual([v for v, _ in got], ["fail", "fail"], got)

    def test_what_few_still_asks_about_has_no_way_around(self):
        self.assertEqual(c.under_few([{"waits": {"bin": True}}, {"waits": {"power": "restart"}}, {"asks": [["buy", "order", "pay", "allowed"]]},
                                      {"asks": [["spring", "which", "winter"]]}, {"asks": [["who"], ["send"]]}, {"nothing": True}]), [])

    def test_what_he_names_again_is_in_front(self):
        world = {"windows": [{"id": "w1", "exe": "explorer.exe", "title": "Documents", "front": True}],
                 "files": [{"path": "Documents/seed_winter.pdf", "days": 3, "size": 1}, {"path": "Documents/soil_test.pdf", "days": 5, "size": 1}]}
        turns = [{"say": "open the seed list", "expect": [{"opened": ["seed_winter"]}]}, {"say": "the cold season one", "expect": [{"opened": ["seed_winter"]}]}]
        seed, soil = ([("open", {"items": [{"kind": "file", "name": n}]})] for n in ("seed_winter", "soil_test"))
        there = [("say", {"text": "It is open already."})]
        self.assertEqual([v for v, _ in self.run_({"world": world, "turns": turns}, [seed, there])], ["pass", "pass"])
        self.assertEqual([v for v, _ in self.run_({"world": world, "turns": turns}, [soil, there])], ["fail", "fail"])
        self.assertEqual([v for v, _ in self.run_({"world": world, "turns": turns}, [seed, soil])], ["pass", "fail"])


class ThePC(unittest.TestCase):
    def pc(self, **world):
        w = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Kiln - Claude - Brave", "front": True}],
             "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "claude", "title": "Kiln - Claude", "showing": True}],
             "elements": {"t1": [{"id": "e1", "label": "Write your prompt to Claude", "role": "edit"}, {"id": "e2", "label": "Kiln", "role": "link"},
                                 {"id": "e3", "label": "Glaze", "role": "link"}]}, **world}
        _, see, hands, pc = fake_world.make(w)
        hands.asks = False
        return see, hands, pc

    def test_replies_chats_and_drafts(self):
        see, hands, pc = self.pc(chats={"t1": {"Kiln": "Kiln chat", "Glaze": "Glaze chat"}}, replies={"t1/Kiln": ["Claude: Hot."]})
        hands.run("type_text", {"text": "how hot", "id": "e1", "enter": True})
        self.assertEqual(pc.sent, {"t1/Kiln": ["how hot"]})
        self.assertIn("You: how hot\nClaude: Hot.", see.text("t1"))
        hands.run("type_text", {"text": "half a", "id": "e1"})
        hands.run("click", {"id": "e3"})
        self.assertIn("Glaze chat", see.text("t1"))
        self.assertNotIn("half a", see.text("t1"))
        hands.run("click", {"id": "e2"})
        self.assertEqual(pc.boxes.get("e1"), "half a")

    def test_words_without_a_box_go_where_the_cursor_stands(self):
        box, find = {"id": "e1", "label": "Type a message", "role": "box"}, {"id": "e5", "label": "Search or start a new chat", "role": "box"}
        chat = {"windows": [{"id": "w1", "exe": "WhatsApp.exe", "title": "WhatsApp", "front": True}], "tabs": []}
        for els, clicks, at in (([box], [], "e1"), ([box, find], [], "e1"), ([box, find], ["e5"], "w1"), ([], [], "w1"),
                                ([box, {**box, "id": "e6", "label": "Caption"}], [], "w1")):
            _, hands, pc = self.pc(**chat, elements={"w1": els})
            for i in clicks:
                hands.run("click", {"id": i})
            hands.run("type_text", {"text": "at eight"})
            self.assertEqual(list(pc.boxes), [at], (els, clicks))
        _, hands, pc = self.pc(tabs=[{"id": "t1", "win": "w1", "pos": 1, "site": "wikipedia", "title": "Tiles", "showing": True}])
        hands.run("type_text", {"text": "at eight"})         # no chat: nobody knows where its cursor is
        self.assertEqual(list(pc.boxes), ["t1"])

    def test_the_chats_go_on_while_it_watches(self):
        see, _, pc = self.pc()
        pc.later = [{"at": pc.t + 150, "in": "t1", "text": "Claude: Fired."}]
        done = see.run("watch", {"until": "changes"}, "tell me when it has answered")
        self.assertIn("Something has changed", done.wait(threading.Event()))
        self.assertEqual(pc.later, [])

    def test_more_loads_on_scrolling_and_words_come_with_time(self):
        see, hands, pc = self.pc(pages={"t1": "newest"}, more={"t1": {"to": "up", "parts": ["older", {"text": "oldest", "elements": [{"id": "e9", "label": "Picture"}]}]}})
        hands.run("scroll", {"to": "down"})
        self.assertEqual(see.text("t1"), "newest")
        hands.run("scroll", {"to": "up"})
        self.assertEqual(see.text("t1"), "older\nnewest")
        self.assertIn("more of it loaded", hands.run("scroll", {"to": "up"}).text)
        self.assertIn("e9", [e["id"] for e in pc.elements["t1"]])
        self.assertIn("the end", hands.run("scroll", {"to": "up"}).text)
        pc.later = [{"at": pc.clock() + 60, "in": "t1", "text": "it is done"}]
        self.assertNotIn("it is done", see.text("t1"))
        pc.sleep(61)
        self.assertIn("it is done", see.text("t1"))


if __name__ == "__main__":
    unittest.main()
