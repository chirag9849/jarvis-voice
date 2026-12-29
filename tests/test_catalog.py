"""The "tell me all commands" page: jarvis.catalog (every command, in buckets) and
jarvis.commands_page (the phrases, the action, the HTML).

Never opens Brave, never writes to data/: the page goes to a temp folder, the opener is
a fake."""
from __future__ import annotations

import re
import sys
import tempfile
import types
import html
import unittest
from pathlib import Path
from unittest import mock

from jarvis import catalog, commands, commands_page, equity, guardian, secondbrain, spend, tools, whichbrowser

ROOT = Path(__file__).resolve().parent.parent
EM = "—"


def _commands_rule_actions() -> set[str]:
    """Every action commands.py's RULES builders (and _guardian / _stocks) return."""
    src = (ROOT / "jarvis" / "commands.py").read_text(encoding="utf-8")
    return set(re.findall(r'(?:lambda m: |else |return )\(?"([a-z_]+)",', src))


class Completeness(unittest.TestCase):
    """A tool or action without a card fails here: add it to catalog.BASE (or the feature
    module's COMMANDS), or, if it isn't something he says, to catalog.PLUMBING."""

    def setUp(self):
        self.have = catalog.all_actions()

    def missing(self, names) -> set[str]:
        return {n for n in names if n not in self.have and n not in catalog.PLUMBING}

    def test_every_tool_spec(self):
        # Model-visible tools and the internal ones (video, pick_video, pick_song,
        # youtube_open, credit): every name tools.Tools.plan can build.
        self.assertEqual(self.missing(s["name"] for s in tools.SPECS), set())

    def test_model_visible_tools_are_claudes_list(self):
        visible = {s["name"] for s in tools.SPECS if not s.get("internal")}
        self.assertTrue({"spotify_play", "screen_task", "add_task"} <= visible)
        self.assertEqual(self.missing(visible), set())

    def test_commands_rules(self):
        acts = _commands_rule_actions()
        self.assertTrue({"jarvis_shutdown", "credit", "api_resume", "spend",
                         "media", "volume", "answer", "ask"} <= acts, acts)
        self.assertEqual(self.missing(acts), set())

    def test_app_routed_actions(self):
        # app._decide_and_act: spend.plan, guardian.plan (guardian / agents /
        # stocks), and "steps" (several actions in one request).
        names = set(spend.FIXED) | {"guardian", "agents", "stocks", "steps"}
        for n in ("guardian", "agents", "stocks"):
            self.assertIsNotNone(guardian.plan(n, {}), n)
        self.assertEqual(self.missing(names), set())

    def test_second_brain(self):
        self.assertEqual(self.missing(secondbrain.TOOLS), set())
        # Every panel button has its own card (all named in the cards' phrases or titles).
        sb = [e for e in catalog.entries("agents") if e["action"] == secondbrain.CONTROL]
        text = " ".join(e["title"].lower() for e in sb)
        for op in secondbrain.CONTROL_ACTIONS:
            word = {"bring_back": "bring back", "show_me": "show me", "open_note": "open the note",
                    "note": "note this", "review": "review", "tour": "tour",
                    "presenter": "presenter"}.get(op, op)
            self.assertIn(word, text, op)

    def test_feature_modules(self):
        for name, expected in catalog.FEATURE_MODULES.items():
            try:
                mod = __import__(name, fromlist=["x"])
            except Exception:
                continue            # not built yet: skipped by the catalog too
            acts = set(getattr(mod, "ACTIONS", ()) or ())
            self.assertEqual(self.missing(acts), set(), name)

    def test_own_module_is_listed(self):
        self.assertIn("jarvis.commands_page", catalog.FEATURE_MODULES)
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.commands_page"],
                         commands_page.ACTIONS)
        self.assertIn("commands_page", self.have)

    def test_plumbing_is_small_and_real(self):
        self.assertEqual(catalog.PLUMBING, {"ignore", "ask"})
        self.assertTrue(catalog.PLUMBING <= set(tools.SPEC_BY_NAME))

    def test_every_card_is_of_something_that_still_exists(self):
        """The other way round: a tool or action that goes takes its card with it."""
        real = {s["name"] for s in tools.SPECS} | _commands_rule_actions() | set(spend.FIXED) | set(secondbrain.TOOLS)
        for name in catalog.FEATURE_MODULES:
            real |= set(__import__(name, fromlist=["x"]).ACTIONS)
        # Said to the app itself, no tool: app._decide_and_act, the listener, jarvis.again and jarvis.control_start.
        real |= {"steps", "terminate", "allowed", "blocked", "wake_over_media", "start_over", "again", "control_mode"}
        self.assertEqual(self.have - real, set())

    def test_the_cards_of_the_app_itself_are_heard_by_it(self):
        from jarvis import again, control_mode, control_start
        self.assertTrue(again.TRY.match("try again"))
        self.assertTrue(control_mode.opens("open control mode", None))
        self.assertTrue(control_mode.leaves("exit control mode"))
        self.assertEqual(control_start.order("set the control mode limit to 300"), ("limit", 300.0))

    def test_new_tool_without_card_fails(self):
        fake = list(tools.SPECS) + [{"name": "brand_new_tool", "parameters": {},
                                     "required": []}]
        self.assertEqual(self.missing(s["name"] for s in fake), {"brand_new_tool"})


class Entries(unittest.TestCase):
    def test_every_entry_valid(self):
        ids = set(catalog.BUCKET_IDS)
        for e in catalog.BASE:
            self.assertIs(catalog.clean(e) is not None, True, e)
            self.assertIn(e["bucket"], ids)
            self.assertTrue(e["say"] and e["does"].strip() and e["title"].strip(), e)
            self.assertLessEqual(len(e["say"]), 8, e["title"])
            for s in [e["does"], e["title"], *e["say"], *e["notes"]]:
                self.assertNotIn(EM, s)
                self.assertNotIn("...", s, s)        # rule 47 spirit: nothing cut
                self.assertNotIn("…", s)

    def test_no_duplicates(self):
        keys = [(e["bucket"], e["action"], e["title"], tuple(e["say"]))
                for e in catalog.entries()]
        self.assertEqual(len(keys), len(set(keys)))

    def test_sorted_by_bucket(self):
        order = [catalog.BUCKET_IDS.index(e["bucket"]) for e in catalog.entries()]
        self.assertEqual(order, sorted(order))

    def test_bucket_filter(self):
        music = catalog.entries("music")
        self.assertTrue(music and all(e["bucket"] == "music" for e in music))
        self.assertEqual(len(catalog.entries("")), len(catalog.entries()))

    def test_buckets(self):
        bs = catalog.buckets()
        self.assertEqual([b[0] for b in bs][:3], ["music", "videos", "web"])
        self.assertEqual(len(bs), 15)
        self.assertTrue(all(len(b) == 3 and b[1] and b[2] for b in bs))

    def test_fixed_phrases_really_match(self):
        """Cards tagged "fixed phrase" and the Guardian / Equity / Second Brain cards:
        each example goes where the card says (commands.py in "model" mode = what runs
        now)."""
        fake_stock = lambda st, said: ("x", {"symbol": said.upper()})
        with mock.patch.object(equity, "find_stock", fake_stock), \
                mock.patch.object(equity, "_saved", lambda: {}), \
                mock.patch.object(secondbrain, "is_running", lambda fresh=False: True):
            for e in catalog.BASE:
                for p in e["say"]:
                    if catalog.FIXED in e["notes"]:
                        got = commands.match(p, mode="model")
                        self.assertEqual(got and got[0], e["action"], p)
                    elif e["action"] == "add_task":
                        self.assertIsNotNone(guardian.adds(p), p)

    def test_own_commands_phrases_match(self):
        for c in commands_page.COMMANDS:
            for p in c["say"]:
                self.assertIsNotNone(commands_page.match(p), p)

    def test_feature_entries_merged_and_cleaned(self):
        mod = types.ModuleType("fake_feature_g")
        mod.ACTIONS = frozenset({"timer"})
        mod.COMMANDS = [
            {"bucket": "timers", "action": "timer", "say": ["set a timer for 10 minutes"],
             "does": "A timer " + EM + " in the box.", "notes": ["works during games"]},
            {"bucket": "timers", "action": "timer", "say": ["set a timer for 10 minutes"],
             "does": "A timer " + EM + " in the box.", "notes": ["works during games"]},
            {"bucket": "nowhere", "action": "x", "say": ["x"], "does": "x"},
            {"bucket": "timers", "action": "y", "say": [], "does": "y"},
        ]
        with mock.patch.dict(sys.modules, {"fake_feature_g": mod}):
            got = catalog.entries("timers", modules={"fake_feature_g": mod.ACTIONS})
            acts = catalog.all_actions(modules={"fake_feature_g": mod.ACTIONS})
        self.assertEqual(len(got), 1)
        self.assertNotIn(EM, got[0]["does"])
        self.assertEqual(got[0]["does"], "A timer, in the box.")
        self.assertIn("timer", acts)

    def test_missing_and_broken_modules_skipped(self):
        broken = types.ModuleType("broken_feature_g")
        broken.COMMANDS = None
        with mock.patch.dict(sys.modules, {"broken_feature_g": broken}):
            got = catalog.entries(modules={"no_such_module_g": frozenset(),
                                           "broken_feature_g": frozenset()})
        self.assertEqual(len(got), len(catalog.entries(modules={})))


class Words(unittest.TestCase):
    def test_bucket_for(self):
        cases = {"spotify": "music", "Spotify": "music", "songs": "music",
                 "music": "music", "youtube": "videos", "netflix": "videos",
                 "prime video": "videos", "hotstar": "videos", "VLC": "videos",
                 "videos": "videos", "ai agents": "agents", "AI agent": "agents",
                 "agents": "agents", "guardian": "agents", "outlook": "agents",
                 "equity": "agents", "stocks": "agents", "second brain": "agents",
                 "orchestrator": "agents", "phone": "phone", "timer": "timers",
                 "routines": "timers", "whatsapp": "chats", "wispr flow": "chats",
                 "email": "email", "pc controls": "pc", "wifi": "pc", "brightness": "pc",
                 "safety": "safety", "memory": "memory", "meetings": "meetings",
                 "summaries": "reading", "the spotify": "music", "spotify related": "music",
                 "jarvis itself": "jarvis", "web": "web", "screens": "apps"}
        for w, b in cases.items():
            self.assertEqual(catalog.bucket_for(w), b, w)
        for w in ("", "banana", "spotify and youtube", "jarvis", "the"):
            self.assertIsNone(catalog.bucket_for(w), w)

    def test_match_all(self):
        for t in ("tell me all commands", "Hey Jarvis, tell me all commands.",
                  "show me all commands", "show me all the commands", "what can you do",
                  "list your commands", "list all your commands", "help", "Jarvis, help",
                  "show me your commands", "what commands do you have",
                  "open the commands page", "saare commands dikhao",
                  "commands", "kya kya kar sakte ho", "show me Jarvis commands", "give me the command list"):
            self.assertEqual(commands_page.match(t), ("commands_page", {"bucket": ""}), t)

    def test_match_tour(self):
        for t in ("show me the tour", "Hey Jarvis, show me the tour.", "open the tutorial", "start the tour again",
                  "give me a tour", "tutorial", "how do I use Jarvis"):
            self.assertEqual(commands_page.match(t), ("commands_page", {"bucket": "tour"}), t)
        for t in ("start the model tour", "play the tour", "search YouTube for a guitar tutorial", "Eras tour",
                  "open the tour video", "how do I use Excel"):
            self.assertIsNone(commands_page.match(t), t)

    def test_match_bucket(self):
        cases = {"show me Spotify commands": "music", "Spotify commands": "music",
                 "what can I say for Spotify": "music", "show me the music commands": "music",
                 "show me the AI agent commands": "agents", "AI agents commands": "agents",
                 "video commands": "videos", "YouTube commands": "videos",
                 "phone commands": "phone", "timer commands": "timers",
                 "show me commands for Netflix": "videos",
                 "what can you do with WhatsApp": "chats",
                 "spotify ke commands dikhao": "music", "list the email commands": "email",
                 "show me the second brain commands": "agents",
                 "show me Spotify related commands": "music",
                 "safety commands": "safety"}
        for t, b in cases.items():
            self.assertEqual(commands_page.match(t), ("commands_page", {"bucket": b}), t)

    def test_negatives(self):
        for t in ("he told me all the commands", "help me with this essay", "help me",
                  "can you help me find my keys", "the commands were wrong",
                  "what can I say", "show me banana commands", "play Spotify",
                  "I'll show you the commands later", "she said tell me all commands",
                  "what can you do about the noise", "Spotify and YouTube commands",
                  "open Spotify", "these are the help desk commands"):
            self.assertIsNone(commands_page.match(t), t)

    def test_alt_disagrees(self):
        self.assertIsNone(commands_page.match("tell me all commands", alt="tell me a joke"))
        self.assertEqual(commands_page.match("show me Spotify commands",
                                             alt="show me spotify commands"),
                         ("commands_page", {"bucket": "music"}))
        self.assertEqual(commands_page.match("help", alt=""), ("commands_page", {"bucket": ""}))


class LooseWords(unittest.TestCase):
    """The class of "what can I say" questions (2026-11-21 11:57: "What are some cool
    commands I can run?" got four examples from Claude in the box, not the page)."""

    def test_questions_about_commands_open_the_page(self):
        cases = {"What are some cool commands I can run?": "",
                 "give me some commands to try": "", "any good commands?": "",
                 "what commands can I use on Spotify": "music",
                 "what else can I ask you": "", "what can I ask you": "",
                 "what else can you do": "", "what else can I say": "",
                 "show me some cool Spotify commands": "music",
                 "Which commands work with Netflix?": "videos",
                 "What are the commands?": "", "what are some things I can say": "",
                 "list some commands for my PC": "pc", "more commands please": "",
                 "what all can you do for me": "", "which commands work with you": ""}
        for t, b in cases.items():
            self.assertEqual(commands_page.match(t), ("commands_page", {"bucket": b}), t)

    def test_look_alikes_stay_with_the_model(self):
        for t in ("open command prompt", "play Commando on Netflix",
                  "can you do me a favour and play Arijit", "what can you do about the volume",
                  "search YouTube for voice commands tutorial", "what is the weather",
                  "what can I run on this laptop", "what should I say to her",
                  "what can I cook tonight", "open the commander app",
                  "what can I say here",                 # the brief module's question
                  "show me banana commands", "Spotify and YouTube commands"):
            self.assertIsNone(commands_page.match(t), t)

    def test_after_claude_answers_in_text(self):
        # jarvis.extras.asks: Claude's text answer is replaced by the page
        self.assertEqual(commands_page.asks("What are some cool commands I can run?"),
                         ("commands_page", {"bucket": ""}))
        self.assertIsNone(commands_page.asks("what is the weather"))
        self.assertIsNone(commands_page.asks(""))

    def test_the_router_sends_the_1157_question_to_the_page(self):
        from jarvis import extras
        with mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "modules", return_value=[commands_page]):
            got = extras.match("What are some cool commands I can run?",
                               "What are some cool commands I can run?")
            self.assertEqual(got, ("commands_page", {"bucket": ""}))
            self.assertEqual(extras.asks("What are some cool commands I can run?"),
                             ("commands_page", {"bucket": ""}))


def _other_browser(render) -> str:
    with mock.patch.object(whichbrowser, "is_brave", lambda: False):
        return render()


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        links = mock.patch.object(commands_page, "_link_on", return_value=True)     # the author's own page
        links.start()
        self.addCleanup(links.stop)

    def tearDown(self):
        commands_page.disable()
        self.tmp.cleanup()

    def test_render(self):
        page = commands_page.render()
        self.assertTrue(page.startswith("<!doctype html>"))
        self.assertIn("</html>", page)
        self.assertIn(html.escape(commands_page.LEAD, quote=True), page)
        # The overview (2026-11-24, "impossible ... to understand"): what to try first,
        # the areas, then every command; every example phrase is still on the page.
        self.assertIn("Try these first", page)
        self.assertIn("What Jarvis can do", page)
        says = {p for e in catalog.entries() for p in e["say"]}
        for phrase, _what in commands_page.STARTERS:
            self.assertIn(phrase, says)
        # The clever ones (2026-11-24 23:27): real phrases, none of the everyday basics.
        self.assertIn("Things you might not know it can do", page)
        self.assertGreaterEqual(len(commands_page.COOL), 12)
        starters = {p for p, _w in commands_page.STARTERS}
        for _t, phrase, _w in commands_page.COOL:
            self.assertIn(phrase, says)
            self.assertNotIn(phrase, starters)
            self.assertIn(html.escape(phrase, quote=True), page)
        for phrases in commands_page.SAMPLES.values():
            for phrase in phrases:
                self.assertIn(phrase, says)
        for phrase in says:
            self.assertIn(html.escape(phrase, quote=True), page)
        grouped = [b for *_x, bs in commands_page.GROUPS for b in bs]
        self.assertEqual(sorted(grouped), sorted(catalog.BUCKET_IDS))
        self.assertNotIn("What you say most", page)      # not enabled: no log read
        for b in catalog.BUCKET_IDS:
            self.assertIn(f'<section id="{b}">', page)
            self.assertIn(f'href="#{b}"', page)
        self.assertIn("location.hash", page)
        self.assertIn("hashchange", page)
        self.assertIn('id="q"', page)
        self.assertNotIn(EM, page)
        self.assertNotRegex(page, r"(?i)<link[^>]+href=\"https?:|<script[^>]+src=|@import|"
                                  r"fonts\.googleapis")
        n = len(catalog.entries())
        self.assertIn(f"{n} commands", page)
        self.assertEqual(page.count('<article class="card"'), n)

    def test_starters_need_no_missing_link(self):
        # A new user's page (phone IR and the Guardian off): every starter works for
        # them, the count stays the same, and the linked ones come back when the link
        # is on (the author's page is unchanged).
        says = {p for e in catalog.entries() for p in e["say"]}
        for phrase, _what in commands_page.FILL_STARTERS:
            self.assertIn(phrase, says)
        linked = set().union(*commands_page.NEEDS.values())
        self.assertLessEqual(linked, catalog.all_actions())
        gone = {p for e in catalog.entries() if e["action"] in linked for p in e["say"]}
        with mock.patch.object(commands_page, "_link_on", side_effect=lambda action: action not in linked):
            shown = [p for p, _w in commands_page.starters(says - gone)]
            page = commands_page.render()
            cool = [p for _t, p, _w in commands_page.cool_ones(says - gone)]
        self.assertEqual(len(shown), len(commands_page.STARTERS))
        self.assertEqual(len(shown), len(set(shown)))
        self.assertFalse((set(shown) | set(cool)) & gone)
        self.assertNotIn("what did my agents do today", page)   # nor in the list, nor on a tile
        self.assertNotIn("how are my stocks", page)
        top = page.split("Things you might not know")[0]      # the "Try these first" part
        self.assertNotIn(">open popcorn<", top)
        self.assertIn(">what time is it<", top)                # works on any PC
        self.assertEqual(commands_page.starters(says), commands_page.STARTERS)
        self.assertEqual(commands_page.cool_ones(says), commands_page.COOL)

    def test_tour(self):
        linked = set().union(*commands_page.NEEDS.values())
        says = {p for e in catalog.entries() if e["action"] not in linked for p in e["say"]}
        for title, lead, phrases, points in commands_page.TOUR:
            for phrase, _what in phrases:                        # one list of commands: the catalog, on any install
                self.assertIn(phrase, says)
            for m in re.findall("\u201c([^\u201d{]+)\u201d", " ".join([title, lead, *points, *(w for _p, w in phrases)])):
                self.assertIn(m.lower(), {p.lower() for p in says} | {"allowed"})
        page = commands_page.render()
        self.assertEqual(page.count('<h2 tabindex="-1">'), 10)
        self.assertEqual(page.count('<svg class="art"'), 9)       # a drawing for every step but the list
        self.assertIn("Hey Jarvis, what time is it", page)
        commands_page.enable({}, opener=lambda url, title: None, wake="models/hey_nova.onnx")
        self.addCleanup(setattr, commands_page, "_wake", commands_page._wake)
        tour = commands_page._tour_html()
        self.assertIn("Say \u201cHey Nova\u201d", tour)
        self.assertNotIn("Jarvis", tour)
        self.assertNotIn("Brave", _other_browser(commands_page._tour_html))

    def test_tour_on_request(self):
        opened = []
        with mock.patch.object(commands_page, "FILE", self.dir / "commands.html"):
            commands_page.enable({}, opener=lambda url, title: opened.append((url.rsplit("/", 1)[1], title)))
            for _ in range(2):                                   # as often as he likes
                p = commands_page.plan(*commands_page.match("show me the tour"))
                self.assertEqual((p.label, p.run()), ("Commands  \u00b7  Tour", "Opened the tour."))
        self.assertEqual(opened, [("commands.html#tour", "Jarvis commands \u00b7 Tour")] * 2)

    def test_render_escapes(self):
        mod = types.ModuleType("fake_feature_esc")
        mod.COMMANDS = [{"bucket": "web", "action": "x_esc", "title": "<b>bold</b>",
                         "say": ['open "<script>alert(1)</script>" & more'],
                         "does": "A & B < C", "notes": ["<i>"]}]
        with mock.patch.dict(sys.modules, {"fake_feature_esc": mod}):
            page = commands_page.render(modules={"fake_feature_esc": frozenset()})
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("A &amp; B &lt; C", page)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", page)
        self.assertIn('<span class="tag">&lt;i&gt;</span>', page)

    def test_render_without_feature_modules(self):
        page = commands_page.render(modules={})
        for b in catalog.BUCKET_IDS:
            self.assertIn(f'<section id="{b}">', page)
        self.assertIn("Nothing here yet", page)     # timers etc. while they're built

    def test_write(self):
        p = commands_page.write(self.dir / "sub" / "commands.html")
        self.assertTrue(p.exists())
        self.assertEqual(p.read_text(encoding="utf-8"), commands_page.render())

    def test_plan_opens_with_hash(self):
        opened = []
        f = self.dir / "commands.html"
        with mock.patch.object(commands_page, "FILE", f):
            commands_page.enable({}, opener=lambda url, title: opened.append((url, title)))
            p = commands_page.plan("commands_page", {"bucket": "music"})
            self.assertEqual(p.label, "Commands  ·  Music")
            self.assertEqual(p.run(), "Opened the Music commands.")
            self.assertTrue(f.exists())
            stamp = f.stat().st_mtime_ns
            self.assertEqual(commands_page.plan("commands_page", {}).run(),
                             "Opened the commands page.")
            self.assertEqual(f.stat().st_mtime_ns, stamp)      # unchanged: not rewritten
        self.assertTrue(opened[0][0].startswith("file:///"))
        self.assertTrue(opened[0][0].endswith("commands.html#music"))
        self.assertEqual(opened[0][1], "Jarvis commands · Music")
        self.assertTrue(opened[1][0].endswith("commands.html"))
        self.assertEqual(opened[1][1], "Jarvis commands · All")

    def test_rewrites_when_catalog_changes(self):
        f = self.dir / "commands.html"
        f.write_text("old page", encoding="utf-8")
        with mock.patch.object(commands_page, "FILE", f):
            commands_page.enable({}, opener=lambda url, title: None)
            commands_page.plan("commands_page", {}).run()
        self.assertIn("<!doctype html>", f.read_text(encoding="utf-8"))

    def test_plan_off_and_bad_args(self):
        f = self.dir / "commands.html"
        with mock.patch.object(commands_page, "FILE", f):
            commands_page.disable()
            self.assertEqual(commands_page.plan("commands_page", {}).run(),
                             "The commands page is off.")
            self.assertFalse(f.exists())
        self.assertIsNone(commands_page.plan("timer", {}))
        with self.assertRaises(tools.ToolError):
            commands_page.plan("commands_page", {"bucket": "banana"})

    def test_url_for_spaces(self):
        u = commands_page.url_for(self.dir / "a b" / "commands.html", "agents")
        self.assertIn("a%20b", u)
        self.assertTrue(u.endswith("#agents"))

    def test_box_lines(self):
        self.assertEqual(commands_page.box_line(""), "Opened the commands page.")
        self.assertEqual(commands_page.box_line("music"), "Opened the Music commands.")
        self.assertEqual(commands_page.box_line("agents"), "Opened the AI agents commands.")


if __name__ == "__main__":
    unittest.main()
