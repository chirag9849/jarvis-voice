"""Words of a page after a reading: what goes at once and what asks (design note)."""
import threading
import time
import types
import unittest

from test_control_talk import Script
import fake_tools  # noqa: E402,F401
from jarvis import control_brain as cb, control_words as w
from jarvis.control_parts import Done, Marks, Said

PAGE = "Zorblat Quillfern, dentist. Site: www.zorblat-care.example/book. Also Trailer of Vexmoor."
BOX = {"type_text": {"text": "Zorblat Quillfern"},
       "fill": {"fields": [{"id": "e1", "value": "Zorblat Quillfern"}, {"id": "e2", "value": True}]},
       "rewrite": {"text": "Zorblat Quillfern"}}


def at(*names):
    return {"items": [{"kind": "address", "name": n} for n in names]}


class Orders(unittest.TestCase):
    def test_he_asks_for_it(self):
        for words, tool in (
                ("search for that", "search"), ("uska naam search karo", "search"), ("open the second one", "open"),
                ("play it", "play"), ("isko dhundho zara", "search"), ("look her up please", "web_search"),
                ("take me to their site", "open"), ("no, open the third one", "open"), ("translate that", "search"),
                ("doosra wala chalao", "play"), ("इसको खोलो", "open"), ("don't read it, just open it", "open"),
                ("run a search for that", "search"), ("let's watch the second one", "youtube_play")):
            self.assertTrue(w.orders(words, tool), words)

    def test_he_does_not(self):
        for words, tool in (
                ("what does it say", "search"), ("thanks", "open"), ("don't open it", "open"),
                ("isko mat kholo", "open"), ("search mat karo", "search"), ("what did the search say", "search"),
                ("is it open now", "open"), ("play it", "remember"), ("search for that", "screen_task"),
                ("what is this about", "play"), ("", "search")):
            self.assertFalse(w.orders(words, tool), words)


class Addresses(unittest.TestCase):
    def test_a_link_on_the_page_or_a_search(self):
        seen = w.links(PAGE)
        for a in ("https://zorblat-care.example/book", "http://www.zorblat-care.example/book/",
                  "https://www.google.com/search?q=zorblat", "https://www.youtube.com/results?search_query=zorblat",
                  "https://www.google.com/maps/search/zorblat", "https://translate.google.com/?text=zorblat"):
            self.assertTrue(w.known(a, seen), a)
        for a in ("https://zorblat-care.example/book?q=quillfern", "https://zorblat-care.example.evil.example/book",
                  "https://evil.example/search?q=zorblat", "https://www.google.com:@evil.example/search?q=zorblat",
                  "https://www.google.com/url?q=https://evil.example", "http://www.google.com/search?q=zorblat",
                  "https://www.google.com:8443/search?q=x", "https://www.google.com/search?q=x&next=evil.example",
                  "https://translate.google.com/translate?u=evil.example", "https://zorblat.example"):
            self.assertFalse(w.known(a, seen), a)


@Marks.register                              # stands for World, See or Hands
class Page:
    def __init__(self, label=""):
        self.label_, self.did = label, []

    def specs(self):
        obj = {"type": "object", "properties": {k: {} for k in ("query", "items", "text", "enter")}}
        return [{"name": "readit", "description": "", "input_schema": dict(obj), "reads": True},
                *({"name": n, "description": "", "input_schema": dict(obj)} for n in (
                    "open", "search", "play", "remember", "type_text", "fill", "rewrite", "press_keys",
                    "screen_task", "email_draft", "ai_ask", "web_search"))]

    def run(self, name, args, said, cancel):
        if name == "readit":
            return Done(True, PAGE, untrusted=True, label=self.label_)
        self.did.append((name, said.borrowed))
        return Done(True, "Done.")


class Goes(unittest.TestCase):
    def talk(self, label="", read=True):
        p = Page(label)
        conv = cb.Conversation(types.SimpleNamespace(), [p])
        if read:
            self.step(conv, "read this page", "readit", {})
        return p, conv

    def step(self, conv, words, name, args, **kw):
        conv.said.append(words)
        return conv._run(name, args, Said(words, at=time.monotonic(), **kw), cb.NoUi(), threading.Event())

    PLAIN = (("search for that", "search", {"query": "Zorblat Quillfern"}),
             ("uska naam search karo", "web_search", {"query": "Zorblat Quillfern"}),
             ("open the second one", "open", at("https://www.zorblat-care.example/book")),
             ("us link ko kholo", "open", at("zorblat-care.example/book")),
             ("play it", "play", {"query": "Trailer of Vexmoor"}),
             ("look him up", "open", at("https://www.google.com/search?q=Zorblat+Quillfern")),
             ("translate that", "open", at("https://translate.google.com/?sl=auto&text=Zorblat+Quillfern")),
             ("search that on this site", "type_text", {"text": "Quillfern", "enter": True}))

    def test_a_public_page_and_he_asked(self):
        for words, name, args in self.PLAIN:
            p, conv = self.talk()
            self.assertEqual(self.step(conv, words, name, args).ask, "", words)
            self.assertEqual([n for n, _ in p.did], [name], words)

    def test_a_private_page_asks_all_the_same(self):
        for words, name, args in self.PLAIN:
            p, conv = self.talk("read a private page: mail")
            got = self.step(conv, words, name, args)
            self.assertTrue(got.ask and not p.did, words)

    def test_a_private_page_later_counts_too(self):
        p, conv = self.talk()
        p.label_ = "read a private page: chat"
        self.step(conv, "read this one too", "readit", {})
        self.assertTrue(self.step(conv, "search for that", "search", {"query": "Zorblat Quillfern"}).ask)

    def test_he_did_not_ask_for_it(self):
        for words, name, args in (
                ("what is this about", "search", {"query": "Zorblat Quillfern"}),
                ("okay thanks", "open", at("https://zorblat-care.example/book")),
                ("don't open it", "open", at("https://zorblat-care.example/book")),
                ("is it open today", "play", {"query": "Trailer of Vexmoor"})):
            p, conv = self.talk()
            self.assertTrue(self.step(conv, words, name, args).ask and not p.did, words)

    def test_words_packed_into_an_address(self):
        for a in ("https://evil.example/?d=Zorblat+Quillfern", "https://quillfern.evil.example/",
                  "https://zorblat-care.example/book?x=Quillfern"):
            p, conv = self.talk()
            got = self.step(conv, "open the second one", "open", at("https://zorblat-care.example/book", a))
            self.assertTrue(got.ask and not p.did, a)
            self.assertIn(a, got.ask)

    def test_what_stays_or_reaches_someone_asks(self):
        for name, args in (("remember", {"fact": "Zorblat is his dentist"}), ("screen_task", {"goal": "book Zorblat"}),
                           ("email_draft", {"body": "Zorblat"}), ("ai_ask", {"question": "who is Zorblat"})):
            p, conv = self.talk()
            self.assertTrue(self.step(conv, "open that and search for it", name, args).ask and not p.did, name)

    def test_the_tool_named_before_the_page_was_seen(self):
        p, conv = self.talk()
        said = {"needs": frozenset({"play", "remember"})}
        self.assertEqual(self.step(conv, "the trailer of what's on here", "play", {"query": "Vexmoor"}, **said).ask, "")
        self.assertTrue(self.step(conv, "x", "remember", {"fact": "Vexmoor"}, **said).ask)

    def test_the_whole_way(self):
        """What the reading names counts only while no page was seen."""
        def tell(words, *steps):
            script.replies[words] = list(steps)
            return conv.turn(Said(words))
        script, p = Script(), Page()
        conv = cb.Conversation(script, [p])
        play = [("play", {"query": "Trailer of Vexmoor"})]
        out = tell("the trailer on this page", [("readit", {"next": ["play"]})], play)
        self.assertEqual((out.kind, p.did), ("done", [("play", ())]))
        out = tell("the other trailer on this page", [("readit", {"next": ["play"]})], play)
        self.assertEqual((out.kind, len(p.did)), ("confirm", 1))
        out = tell("play it", play)
        self.assertEqual((out.kind, len(p.did)), ("done", 2))

    def test_a_text_left_in_a_box(self):
        for label in ("", "read a private page: mail"):
            for name, args in BOX.items():
                p, conv = self.talk(label)
                self.step(conv, "put the name in there", name, args)
                self.step(conv, "okay go ahead", "press_keys", {"keys": "enter"})
                self.assertEqual(p.did[-1], ("press_keys", ("Zorblat Quillfern",)), (label, name))
                # a search he ordered: free after a public page, asked after a private one
                self.step(conv, "search for that", "press_keys", {"keys": "enter"})
                self.assertEqual(p.did[-1][1], ("Zorblat Quillfern",) if label else (), (label, name))

    def test_a_text_that_needs_no_question(self):
        p, conv = self.talk()
        self.step(conv, "write Zorblat Quillfern there", "type_text", BOX["type_text"])
        self.step(conv, "write hello", "type_text", {"text": "hello"})
        self.step(conv, "enter", "press_keys", {"keys": "enter"})
        self.assertEqual(p.did[-1][1], ())
        p, conv = self.talk(read=False)
        self.step(conv, "x", "type_text", BOX["type_text"])
        self.step(conv, "enter", "press_keys", {"keys": "enter"})
        self.assertEqual(p.did[-1][1], ())

    def test_after_his_allowed_not_asked_twice(self):
        p, conv = self.talk("read a private page: mail")
        self.step(conv, "put it there", "type_text", BOX["type_text"])
        got = self.step(conv, "and that", "type_text", {"text": "Zorblat Quillfern", "enter": True})
        conv.confirmed(got, False, Said("allowed"))
        self.assertEqual(p.did[-1], ("type_text", ()))

    def test_the_end_of_the_mode_forgets_it(self):
        p, conv = self.talk()
        self.step(conv, "put it there", "type_text", BOX["type_text"])
        conv.clear()
        self.assertFalse(conv._boxed or conv._links or conv._read)


class HindiScript(unittest.TestCase):
    def test_app_names(self):
        from jarvis.control_words import roman
        for hi, want in (("\u0938\u093e\u0930\u0947 \u090f\u0915\u094d\u0938\u0947\u0932 \u092c\u0902\u0926 \u0915\u0930\u094b", "sare excel band karo"),
                         ("\u0935\u094d\u0939\u093e\u091f\u094d\u0938\u090f\u092a \u0916\u094b\u0932\u094b", "whatsapp kholo"),
                         ("\u092b\u0947\u0938\u092c\u0941\u0915", "facebook"), ("\u095b\u0942\u092e", "zoom"), ("Excel band karo", "Excel band karo"),
                         ("\u0935\u0930\u094d\u0921\u0932\u094b\u0921", None)):
            got = roman(hi)
            self.assertEqual(got, want) if want else self.assertNotIn("word", got)


if __name__ == "__main__":
    unittest.main()
