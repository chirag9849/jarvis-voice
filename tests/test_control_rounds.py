"""How many questions to Claude an order takes, and how long (24 Dec 2026). A scripted Claude that answers after a set time, on a
made-up PC whose steps take a set time. All times are real but small: one round here is ROUND_S, a slow step SLOW_S.

Three switches save a round, all off as delivered: close=early, read=ahead, box=on (control_brain.SWITCHES). Each with what it must
never do: call an order done that isn't, act on an answer that isn't whole, send a private page unasked, go on after a stop."""
import threading
import time
import unittest

import tests  # noqa: F401 (off Windows: the stand-ins for its modules)
from jarvis import control_brain as cb
from jarvis import control_meant, control_see, control_whole
from jarvis.control_parts import Done, Said
from tests import fake_world
from tests.test_control_tier import few

ROUND_S, SLOW_S = 0.25, 0.40
NEW = {"close": "early", "read": "ahead", "box": "on"}
BOX = [{"id": "e10", "label": "Write your prompt", "role": "edit"}, {"id": "e11", "label": "Send message", "role": "button"},
       {"id": "e12", "label": "Glaze recipes 2019", "role": "link"}]
KILN = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Kiln - Claude - Brave", "front": True},
                    {"id": "w2", "exe": "notepad.exe", "title": "towns - Notepad"}],
        "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "claude", "title": "Kiln - Claude", "showing": True},
                 {"id": "t2", "win": "w1", "pos": 2, "site": "youtube", "title": "Cat falls off shelf - YouTube"},
                 {"id": "t3", "win": "w1", "pos": 3, "site": "zomato", "title": "Dosa plaza - Zomato"}],
        "pages": {"t1": "Kiln\nClaude: Which glaze shall I note?"}, "elements": {"t1": BOX}, "volume": 40,
        "playing": {"where": "youtube", "title": "Cat falls off shelf"}}
MAIL = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Inbox - Gmail - Brave", "front": True}],
        "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox - Gmail", "showing": True}],
        "pages": {"t1": "Rent overdue from Asha"}, "elements": {"t1": [{"id": "e1", "label": "Reply to Asha", "role": "edit"}]}}

THERE = [("all_there", {})]


def want(*now):
    return "want", {"now": [{"be": b, "what": w} for b, w in now]}


class Slow:
    """Claude after ROUND_S. mind(his words, the last thing he is told, the results) -> the calls."""

    def __init__(self, mind, wait=ROUND_S):
        self.mind, self.wait, self.asked, self.dropped, self.lock = mind, wait, [], 0, threading.Lock()

    def send(self, req, emit, stopped):
        with self.lock:
            self.asked.append(req)
            n = len(self.asked)
        if stopped.wait(self.wait):
            self.dropped += 1
            return "", None, ""
        last = req["messages"][-1]["content"]
        got = self.mind(last[-1]["text"], [c for m in req["messages"] for c in m["content"] if c.get("type") == "tool_result"])
        for i, (name, args) in enumerate(got):
            emit(cb.Call(f"toolu_{n}_{i}", name, {"leads_to": "opens", **args} if name == "click" else dict(args), ""))
        return "tool_use", None, ""


def staged(*rounds):
    """One list of calls a round, then all_there."""
    def mind(told, results):
        n = sum(1 for i in range(1, len(rounds) + 1) if len(results) >= sum(map(len, rounds[:i])))
        return list(rounds[n]) if n < len(rounds) else THERE
    return mind


class Base(unittest.TestCase):
    def begin(self, mind, world=KILN, slow=(), **sw):
        few(self)
        self.world, self.see, self.hands, self.pc = fake_world.make(world)
        self.claude = Slow(mind)
        self.conv = cb.Conversation(self.claude, [self.world, self.see, self.hands], self.world, switches=sw)
        real, self.ran = self.conv._run, []

        def run(name, args, *a, **k):
            self.ran.append(name)
            if name in slow:
                time.sleep(SLOW_S)
            return real(name, args, *a, **k)
        self.conv._run = run

    def say(self, words, **k):
        n, t = len(self.claude.asked), time.monotonic()
        out = self.conv.turn(Said(words, at=t), **k)
        self.took, self.asked = time.monotonic() - t, len(self.claude.asked) - n
        self.waited = len([1 for name, _, f in out.trace if name == "ask" and not isinstance(f, cb.Known)])
        return out

    def told(self, k=-1):
        return self.claude.asked[k]["messages"][-1]["content"][-1]["text"]


def then(*first, after=THERE):
    """Its steps, then that this was all."""
    return lambda told, results: list(first) if not results else list(after)


CHATTY = "too cluttered, shut the YouTube one and the Zomato one, not my writing"
CLOSES = want(("closed", "t2"), ("closed", "t3")), ("close", {"ids": ["t2", "t3"]})


class ClosingQuestion(Base):
    def test_the_answer_is_there_when_the_step_ends(self):
        self.begin(then(*CLOSES), slow=("close",))
        self.assertEqual(self.say(CHATTY).kind, "done")
        old, rounds = self.took, self.asked
        self.begin(then(*CLOSES), slow=("close",), close="early")
        self.assertEqual(self.say(CHATTY).kind, "done")
        self.assertEqual((rounds, self.asked, self.ran), (2, 2, ["close"]))      # no question more, but asked beside the step
        self.assertLess(self.took, old - 0.6 * ROUND_S)
        self.assertIn(cb.BEING_DONE, str(self.claude.asked[1]["messages"]))
        self.assertNotIn(cb.BEING_DONE, str(self.conv.turns))                    # what it is kept with is the real result
        self.assertIn("Closed", str(self.conv.turns))

    def test_a_step_that_failed_is_never_all(self):
        def mind(told, results):
            return list(CLOSES) if not results else THERE if cb.CLOSE_EARLY in told else [("say", {"text": "The Zomato tab is still there."})]
        self.begin(mind, slow=("close",), close="early")
        real = self.conv._run
        self.conv._run = lambda name, *a, **k: (real(name, *a, **k), Done(False, "Nothing was closed."))[1]
        out = self.say(CHATTY)
        self.assertEqual((out.kind, out.text), ("said", "The Zomato tab is still there."))
        self.assertIn("Nothing was closed", str(self.claude.asked[-1]["messages"][-1]))

    def test_anything_but_a_bare_yes_is_asked_again_with_the_results(self):
        for early in ([("look_again", {})], [("open", {"items": [{"kind": "app", "name": "paint"}]})], [("say", {"text": "Closed both."})]):
            def mind(told, results, early=early):
                return list(CLOSES) if not results else early if cb.CLOSE_EARLY in told else THERE
            self.begin(mind, slow=("close",), close="early")
            out = self.say(CHATTY)
            self.assertEqual((out.kind, self.ran), ("done", ["close"]), early)   # what it said early is never carried out
            self.assertIn("Closed", str(self.claude.asked[-1]["messages"][-1]))

    def test_a_quick_step_costs_no_time_when_the_early_answer_is_no_use(self):
        def mind(told, results):
            return list(CLOSES) if not results else [("look_again", {})] if cb.CLOSE_EARLY in told else THERE
        self.begin(mind)
        self.say(CHATTY)
        old = self.took
        self.begin(mind, close="early")
        self.say(CHATTY)
        self.assertLess(self.took, old + 0.5 * ROUND_S)

    def test_only_after_the_last_step_and_not_when_it_goes_by_itself(self):
        self.begin(then(("volume", {"level": 30})), close="early")
        self.assertEqual((self.say("volume 30").kind, self.asked), ("done", 1))
        self.begin(lambda t, r: [("elements", {"next": ["click"]})] if not r else [("click", {"id": "e12"})] if len(r) == 1 else THERE,
                   slow=("click", "elements"), close="early")
        self.say("open the glaze recipes there, I mean the old ones that we wrote down in the year before last one I think")
        self.assertFalse(any(cb.CLOSE_EARLY in str(q["messages"][-1]) for q in self.claude.asked))       # a page may come up: it looks first

    def test_what_was_typed_and_not_sent_is_no_end(self):
        text = "Celadon came out best of all of them, four of six pots, and the others had cracks near the foot."
        def mind(told, results):
            if not results:
                return [("type_text", {"id": "e10", "text": text, "enter": False})]
            return THERE if cb.CLOSE_EARLY in told or len(results) > 1 else [("click", {"id": "e11"})]
        self.begin(mind, slow=("type_text",), close="early")
        self.say("tell this one that celadon came out best of all of them, four of six pots, and the others had cracks near the foot")
        self.assertEqual(self.ran, ["type_text", "click"])

    def test_a_stop_ends_all_of_it(self):
        cancel = threading.Event()
        self.begin(then(*CLOSES), slow=("close",), close="early")
        threading.Timer(ROUND_S + SLOW_S / 3, cancel.set).start()
        out = self.say(CHATTY, cancel=cancel)
        self.assertEqual((out.kind, self.ran), ("stopped", ["close"]))
        time.sleep(ROUND_S)
        self.assertLessEqual(len(self.claude.asked), 2)

    def test_what_he_adds_meanwhile_is_heard(self):
        """It was asked early whether that was all: that was before these words."""
        def mind(told, results):
            if "make it quieter" in str(self.claude.asked[-1]["messages"][-1]) + told and not any("20" in str(r) for r in results):
                return [("volume", {"level": 20})]
            return list(CLOSES) if not results else THERE
        self.begin(mind, slow=("close",), close="early")
        box = cb.NoUi()
        jobs = []
        box.began = jobs.append
        threading.Timer(ROUND_S + SLOW_S * 0.9, lambda: jobs[0].add(Said("and make it quieter"))).start()
        out = self.say(CHATTY, ui=box)
        self.assertEqual((out.kind, self.ran), ("done", ["close", "volume"]))

    def test_no_early_question_that_cannot_be_the_last_word(self):
        for words, calls in (("which one is that", [want(("told", "what it is")), ("volume", {"level": 41})]),
                             ("the kiln notes, get them, and the towns", [want(("open", "Paint"), ("open", "Calculator")), ("open", {"items": [{"kind": "app", "name": "Paint"}]})]),
                             ("make it quieter and close the YouTube tab", [want(("volume", "20"), ("closed", "t2")), ("volume", {"level": 20}), ("close", {"ids": ["t2"]})])):
            self.begin(then(*calls), slow=("volume", "open", "close"), close="early")
            self.say(words)
            self.assertFalse(any(cb.CLOSE_EARLY in str(q["messages"][-1]) for q in self.claude.asked), words)

    def test_an_answer_that_was_cut_off_asks_nothing_early(self):
        self.begin(then(*CLOSES), slow=("close",), close="early")
        send = self.claude.send
        self.claude.send = lambda *a: ("max_tokens" if len(self.claude.asked) < 1 else "tool_use", *send(*a)[1:])
        self.say(CHATTY)
        self.assertFalse(any(cb.CLOSE_EARLY in str(q["messages"][-1]) for q in self.claude.asked))


class PageQuestion(Base):
    ASKS = "what does this say"

    @staticmethod
    def mind(told, results):
        return [("say", {"text": "It asks which glaze to note."})] if results else [want(("told", "the page")), ("look", {"what": "page", "next": []})]

    def test_one_round_in_place_of_two(self):
        self.begin(self.mind)
        self.assertEqual((self.say(self.ASKS).text, self.asked), ("It asks which glaze to note.", 2))
        old = self.took
        self.begin(self.mind, read="ahead")
        out = self.say(self.ASKS)
        self.assertEqual((out.kind, out.text, self.asked), ("said", "It asks which glaze to note.", 1))
        self.assertLess(self.took, old - 0.6 * ROUND_S)
        self.assertEqual(self.ran, ["look"])                                     # by the ordinary door, with all that it notes
        self.assertIn("glaze", self.conv._read)
        self.assertEqual(self.claude.asked[0]["messages"][-1]["content"][0]["content"][0]["text"].count("from_screen"), 2)

    def test_asked_while_he_may_still_go_on(self):
        self.begin(self.mind, read="ahead")
        said = Said(self.ASKS)
        flight = self.conv.ahead(said)
        self.assertEqual(self.ran, [])
        time.sleep(ROUND_S * 1.5)
        out = self.say(self.ASKS, flight=flight)
        self.assertEqual((out.text, self.asked), ("It asks which glaze to note.", 0))
        self.assertLess(self.took, ROUND_S)

    def test_another_page_in_front_by_then_is_read_itself(self):
        self.begin(self.mind, read="ahead")
        flight = self.conv.ahead(Said(self.ASKS))
        self.pc.he("tab", "t2")
        self.assertEqual(self.world.snapshot().looking_at(), "t2")
        self.pc.pages["t2"] = "A cat falls."
        self.say(self.ASKS, flight=flight)
        self.assertGreaterEqual(self.asked, 1)
        self.assertIn("A cat falls", str(self.claude.asked[-1]["messages"]))
        self.assertNotIn("Which glaze", str(self.claude.asked[-1]["messages"]))

    def test_a_private_page_is_not_sent_before_claude_asks(self):
        self.begin(self.mind, MAIL, read="ahead")
        self.conv.ahead(Said(self.ASKS))
        self.conv.ahead(Said("read this mail"))
        self.assertNotIn("Asha", str(self.claude.asked))

    def test_an_order_reads_nothing_ahead(self):
        self.begin(self.mind, read="ahead")
        for words in ("open the calculator", "read this and send it to Riya", "what time is it", "what does the other tab say",
                      "press the second one", "next song", "what song is this", "is my timer still running"):
            self.assertIsNone(self.conv._reads_ahead(Said(words)), words)
        self.assertIsNone(self.conv._reads_ahead(Said(self.ASKS, unsure=True)))
        for words in ("what does this say", "isme kya likha hai", "summarise this page", "what are the deadlines on this page"):
            self.assertIsNotNone(self.conv._reads_ahead(Said(words)), words)
            self.assertTrue(control_meant.asks_this_page(Said(words)), words)

    def test_what_the_page_asks_for_is_still_not_done(self):
        """After a question that read a page, no tool may act: as if Claude had read it itself."""
        seen = []
        for sw in ({}, {"read": "ahead"}):
            self.begin(lambda t, r: self.mind(t, r) if not r else [("close", {"ids": ["w2"]}), ("say", {"text": "ok"})] if len(r) < 2 else
                       [("say", {"text": "ok"})], **sw)
            self.say(self.ASKS)
            seen.append(any(w.id == "w2" for w in self.world.snapshot().windows))
        self.assertEqual(seen[0], seen[1])
        self.assertTrue(seen[1])

    def test_a_stop_drops_the_question(self):
        cancel = threading.Event()
        self.begin(self.mind, read="ahead")
        threading.Timer(ROUND_S / 3, cancel.set).start()
        self.assertEqual(self.say(self.ASKS, cancel=cancel).kind, "stopped")
        time.sleep(0.05)
        self.assertEqual((self.claude.dropped, len(self.claude.asked)), (1, 1))


class TheBox(Base):
    WORDS = "tell this one that celadon it is"

    @staticmethod
    def mind(told, results):
        if "e10" in told or results:
            return THERE if any("Wrote" in str(r) for r in results) else [("type_text", {"id": "e10", "text": "Celadon it is.", "enter": True})]
        return [("elements", {"next": ["type_text"]})]

    def test_the_text_box_goes_with_an_order_to_write_there(self):
        self.begin(self.mind)
        self.say(self.WORDS)
        old = self.asked
        self.begin(self.mind, box="on")
        out = self.say(self.WORDS)
        self.assertEqual((out.kind, self.ran, old - self.asked), ("done", ["type_text"], 1))
        self.assertIn('e10 edit "Write your prompt"', self.told(0))
        self.assertIn('e11 button "Send message"', self.told(0))
        self.assertNotIn("Glaze recipes", self.told(0))                          # nothing else of the page

    def test_never_of_a_private_page_nor_for_another_place(self):
        self.begin(self.mind, MAIL, box="on")
        self.say("isko likho ki kal aaunga")
        self.assertNotIn("Reply to Asha", self.told(0))
        for words in ("tell the bakery chat that walnut bread is 210", "tell Riya that this one is hot", "open claude and ask it for a recipe",
                      "don't tell it anything", "what does it say", "write that this is hot"):
            self.assertFalse(control_whole.writes_here(Said(words)), words)
        for words in (self.WORDS, "isko bolo ki garam hai", "tell it yes, it can make the page", "is chat mein likho ki garam hai", "type hello here"):
            self.assertTrue(control_whole.writes_here(Said(words)), words)

    def test_only_boxes(self):
        self.assertEqual(control_see.only_boxes('heading "Mia"\ne1 link "Send"\ne2 button "Send"'), "")
        self.assertEqual(control_see.only_boxes('e1 link "Home"\ne2 number box "Copies"\ne3 button "Send now" [disabled]\nand 4 more: elements lists them'),
                         'e2 number box "Copies"\ne3 button "Send now" [disabled]')


CATS = [{"id": "e20", "label": "Subscribe", "role": "button"}, {"id": "e21", "label": "Share", "role": "button"}]


class AfterASwitch(Base):
    """The page he ordered it to go to: its names come with the result, so it needn't be listed first (25 Dec 2026)."""
    AT_CATS = {**KILN, "elements": {**KILN["elements"], "t2": CATS}}
    AT_CLAUDE = {**KILN, "tabs": [dict(t, showing=t["id"] == "t2") for t in KILN["tabs"]]}

    def goes(self, words, tab, world, step, listed, **sw):
        """Claude switches, then does `step` as soon as it has been told of the control `listed`, and lists the page when it wasn't."""
        def mind(told, results):
            seen = str(self.claude.asked[-1]["messages"])
            if not results:
                return [("switch", {"id": tab})]
            if step[0] in self.ran:
                return THERE
            return [step] if listed in seen else [("elements", {"next": [step[0]]})]
        self.begin(mind, world, **sw)
        return self.say(words)

    def test_a_press_there_needs_no_list(self):
        for words in ("go to the youtube tab and press subscribe", "go to the youtube tab and subscribe"):
            out = self.goes(words, "t2", self.AT_CATS, ("click", {"id": "e20"}), "Subscribe\"")
            self.assertEqual((out.kind, self.ran), ("done", ["switch", "click"]), words)
            self.assertIn('e20 button "Subscribe"', self.told(1))
            self.assertIn("<from_screen>", self.told(1))
            self.assertEqual(self.conv._called.get("e20"), "Subscribe")          # the gate knows what it presses

    def test_writing_there_needs_no_list(self):
        for box in ("off", "on"):
            out = self.goes("go to the claude tab and write garlic naan in it", "t1", self.AT_CLAUDE,
                            ("type_text", {"id": "e10", "text": "garlic naan", "enter": True}), "Write your prompt", box=box)
            self.assertEqual((out.kind, self.ran), ("done", ["switch", "type_text"]), box)
            self.assertNotIn("Glaze recipes", self.told(1))      # only the box and the button that sends

    def test_nothing_of_a_private_page_or_of_one_he_does_not_point_at(self):
        mail = {**KILN, "tabs": [*KILN["tabs"], {"id": "t4", "win": "w1", "pos": 4, "site": "gmail", "title": "Inbox - Gmail"}],
                "elements": {"t4": [{"id": "e30", "label": "Reply to Asha", "role": "button"}]}}
        self.goes("go to the gmail tab and press reply", "t4", mail, ("click", {"id": "e30"}), "Reply to Asha")
        self.assertNotIn("Asha", self.told(1))
        for words in ("go to the youtube tab, it is too loud in here", "go to the youtube tab and don't press anything"):
            self.goes(words, "t2", self.AT_CATS, ("volume", {"level": 20}), "t2")
            self.assertFalse(any("Subscribe" in str(q["messages"]) for q in self.claude.asked), words)

    def test_nothing_of_a_chat_between_people(self):
        """Whose chat is open has to be seen first: the box alone sent a message to the wrong person (review, 25 Dec 2026)."""
        for site, title in (("whatsapp", "WhatsApp"), ("", "Rohan - Messenger"), ("linkedin", "Messaging | LinkedIn"), ("", "Some page")):
            chat = {**KILN, "tabs": [*KILN["tabs"], {"id": "t4", "win": "w1", "pos": 4, "site": site, "title": title}],
                    "elements": {"t4": [{"id": "e30", "label": "Type a message", "role": "text box"}, {"id": "e31", "label": "Send", "role": "button"}]}}
            for words in ("go to that tab and tell Priya I am late", "go to that tab and write I am late", "go to that tab and press send"):
                self.goes(words, "t4", chat, ("type_text", {"id": "e30", "text": "I am late", "enter": True}), "Type a message", box="on")
                self.assertNotIn("Type a message", self.told(1), (title, words))
                self.assertNotIn("e31", self.told(1), (title, words))

    def test_only_right_after_the_switch(self):
        def mind(told, results):
            return [("switch", {"id": "t2"}), ("volume", {"level": 30})] if not results else THERE
        self.begin(mind, self.AT_CATS)
        self.say("go to the youtube tab and press subscribe, volume 30")
        self.assertNotIn("Subscribe", self.told(1))


class SoundsLikeClose(Base):
    """25 Dec 2026: "clothes the reddit tab" was searched for."""

    def hears(self, words, alt="", world=KILN):
        def mind(told, results):
            if results:
                return THERE
            return [("close", {"ids": ["t3"]})] if "\"close\"" in told else [("search", {"query": words})]
        self.begin(mind, world)
        return self.say(words, **({"alt": alt} if alt else {}))

    def test_what_he_names_is_open(self):
        for words in ("clothes the zomato tab", "Clothes zomato.", "please clause the dosa tab", "clothes this tab", "okay jarvis cloths the zomato one"):
            self.hears(words)
            self.assertEqual(self.ran, ["close"], words)

    def test_clothes_stay_clothes(self):
        shop = {**KILN, "tabs": [*KILN["tabs"], {"id": "t4", "win": "w1", "pos": 4, "site": "myntra", "title": "Clothes for men - Myntra"}]}
        for words, world in (("clothes, show me some on zomato", KILN), ("clothes and shoes from zomato", KILN), ("clothes sale zomato", KILN),
                             ("clothes are still in the machine", KILN), ("clothes for a wedding", KILN), ("clothes the reddit tab", KILN),
                             ("put on some clothes", KILN), ("search clothes on zomato", KILN), ("clothes tab on myntra", shop),
                             ("cloud tab next to zomato", KILN), ("clothes", KILN)):
            self.hears(words, world=world)
            self.assertNotIn("\"close\"", self.told(0), words)


class SearchFor(unittest.TestCase):
    """find=ends: a search and a tab he asked to see end with their deed, whatever word he used."""

    @staticmethod
    def ends(words, name, args, text, plain=True):
        from jarvis.control_wish import Order, Step
        order = Order(1, words)
        order.steps = [Step(name, args, "done", Done(True, text))]
        return control_whole.brief(Said(words), order, plain=plain)

    def test_the_same_order_in_other_words(self):
        ask = ("ai_ask", {"prompt": "cake recipe"}, "Asked Claude (t1).")
        tab = ("switch", {"id": "t2"}, 'YouTube tab "Cat falls off shelf" (t2) is in front.')
        for words, step in (("search for a cake recipe in claude", ask), ("please search for a cake recipe in claude", ask),
                            ("show me the youtube tab", tab), ("pull up youtube", tab)):
            self.assertTrue(self.ends(words, *step), words)
            self.assertFalse(self.ends(words, *step, plain=False), words)
        for words, step in (("search for a cake recipe and tell me the shortest one", ask), ("search for a cake recipe?", ask),
                            ("show me how much the cat costs", tab), ("show me the price of the cat", tab),
                            ("show me the youtube tab and pause it", tab), ("what is on youtube", tab),
                            ("search for a cake recipe in claude", tab)):
            self.assertFalse(self.ends(words, *step), words)


class TypicalOrders(Base):
    """The table: rounds that he waits for, and seconds, before and after."""
    OPEN = ("open", {"items": [{"kind": "app", "name": "Paint"}]})
    ORDERS = (                                   # (his words, Claude's steps, slow steps, rounds he waits for: before, after)
        ("open paint", [want(("open", "Paint")), OPEN], ("open",), 1, 1),
        ("next song", [("media", {"do": "next"})], (), 1, 1),
        ("volume 30", [("volume", {"level": 30})], (), 1, 1),
        ("close this tab", [("close", {"ids": ["t1"]})], (), 1, 1),
        ("go to the youtube tab", [("switch", {"id": "t2"})], (), 1, 1),
        ("go back", [("press_keys", {"keys": "alt+left"})], (), 1, 1),
        ("full screen", [("press_keys", {"keys": "f11"})], (), 1, 1),
        (CHATTY, list(CLOSES), ("close",), 2, 2),
        ("what does this say", None, (), 2, 1),
        ("isme kya likha hai", None, (), 2, 1),
        ("summarise this page", None, (), 2, 1),
        ("tell this one that celadon it is", "box", ("type_text",), 3, 2),
        ("scroll down and open the glaze recipes", staged(
            [("press_keys", {"keys": "pagedown"}), ("elements", {"next": ["click"]})], [("click", {"id": "e12"})]), (), 3, 3),
        ("go to the claude tab and write garlic naan in it", staged(
            [("switch", {"id": "t1"}), ("elements", {"next": ["type_text"]})],
            [("type_text", {"id": "e10", "text": "garlic naan", "enter": True})]), ("type_text",), 3, 3),
        ("show me the youtube tab", [("switch", {"id": "t2"})], (), 2, 1))

    def play(self, words, steps, slow, **sw):
        mind = PageQuestion.mind if steps is None else TheBox.mind if steps == "box" else steps if callable(steps) else then(*steps)
        self.begin(mind, slow=slow, **sw)
        out = self.say(words)
        self.assertIn(out.kind, ("done", "said"), words)
        return self.waited, self.took

    def test_rounds_and_seconds(self):
        sums, rows = [0.0, 0.0], []
        for words, steps, slow, before, after in self.ORDERS:
            old, new = self.play(words, steps, slow, find="asked"), self.play(words, steps, slow, **NEW)
            rows.append((words, old, new))
            self.assertEqual((old[0], new[0]), (before, after), words)
            self.assertLess(new[1], old[1] + 0.5 * ROUND_S, words)
            sums = [a + b[1] for a, b in zip(sums, (old, new))]
        self.assertLess(sums[1], sums[0] - 3 * ROUND_S)
        if __name__ == "__main__":
            for words, old, new in rows:
                print(f"{words[:60]:60} {old[0]} -> {new[0]}   {old[1]:.2f} -> {new[1]:.2f} s")


class Switches(unittest.TestCase):
    def test_off_as_delivered_and_read_from_a_line(self):
        self.assertEqual([cb.SWITCHES[k] for k in NEW], ["asked", "asked", "off"])
        self.assertEqual(cb.switches("close=early,read=ahead,box=on"), NEW)


if __name__ == "__main__":
    unittest.main()
