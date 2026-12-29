"""The "Who's watching?" profile picker (jarvis.profiles, design note: "pre-record
what profile I am choosing ... tell it to Jarvis directly").

Everything here is fake: the screen (OCR lines, clicks, the address), the clock, the
eyes, the store (a temp file). Nothing may touch the owner's real Brave, mouse, OCR,
network or data/ files."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import catalog, extras, profiles as P
from jarvis import tools


class Base(unittest.TestCase):
    """profiles on, with a temp store and a fake screen."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "profiles.json"
        self.store = P.Store(self.path)
        self.p = [mock.patch.object(P, "STORE", self.store),
                  mock.patch.object(P, "_ON", True),
                  mock.patch.object(P, "_CFG", dict(P.DEFAULTS))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

# ---- reading the page ------------------------------------------------------------------

# ---- his answer ---------------------------------------------------------------------------

class Answers(unittest.TestCase):
    def test_never_mind_and_new_commands(self):
        self.assertEqual(P.parse_choice("never mind"), "")
        for said in ("pause the video", "what time is it", "open YouTube and play lofi music"):
            self.assertIsNone(P.parse_choice(said), said)
        self.assertEqual(P.parse_choice("Priya"), ("name", "Priya"))

    def test_numbers_and_ordinals(self):
        for said, want in (("profile 2", 2), ("2", 2), ("the second one", 2), ("second", 2),
                           ("Profile number three.", 3), ("first", 1), ("4th", 4),
                           ("doosra", 2), ("do", 2), ("teesra wala", 3), ("pehla", 1),
                           ("the last one", -1)):
            self.assertEqual(P.parse_choice(said), ("place", want), said)


# ---- the question and running the request again -------------------------------------------

# ---- his fixed phrases -----------------------------------------------------------------------

class Phrases(Base):
    def test_phrases(self):
        cases = {
            "set my Netflix profile to Arjun": ("netflix", "set", "Arjun", None),
            "Set my Netflix profile to Arjun.": ("netflix", "set", "Arjun", None),
            "use profile 2 on Netflix": ("netflix", "set", "", 2),
            "use the second profile on Netflix": ("netflix", "set", "", 2),
            "Use Arjun's profile on Prime Video.": ("prime", "set", "Arjun", None),
            "set my Prime Video profile to Arjun": ("prime", "set", "Arjun", None),
            "make Arjun my default Hotstar profile": ("hotstar", "set", "Arjun", None),
            "netflix pe profile do use karo": ("netflix", "set", "", 2),
            "change my default Netflix profile": ("netflix", "change", "", None),
            "change my Prime Video profile": ("prime", "change", "", None),
            "forget my Hotstar profile": ("hotstar", "clear", "", None),
            "what's my Netflix profile": ("netflix", "show", "", None),
            "What is my JioHotstar profile?": ("hotstar", "show", "", None),
            "which profile do you use on Netflix": ("netflix", "show", "", None),
        }
        for said, (site, op, name, place) in cases.items():
            got = P.parse(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got[0], "stream_profile")
            self.assertEqual((got[1]["site"], got[1]["op"], got[1]["name"], got[1]["place"]),
                             (site, op, name, place), said)

    def test_not_these(self):
        for said in ("play Netflix", "open my profile", "play The Profile on Netflix",
                     "use subtitles on Netflix", "set a timer for 10 minutes",
                     "play Mockingjay Part 1 on Prime Video", "change the profile picture"):
            self.assertIsNone(P.parse(said), said)

    def test_second_hearing_disagrees(self):
        self.assertIsNone(P.match("set my Netflix profile to Arjun",
                                  "what's my Hotstar profile"))
        self.assertIsNotNone(P.match("set my Netflix profile to Arjun",
                                     "set my Netflix profile to Arjin"))

    def run_plan(self, said):
        name, args = P.parse(said)
        return P.plan(name, args).run()

    def test_set_show_clear(self):
        out = self.run_plan("set my Netflix profile to Arjun")
        self.assertIn("I'll pick Arjun", out)
        self.assertEqual(self.store.get("netflix"), {"name": "Arjun", "place": None})
        self.assertIn("Arjun", self.run_plan("what's my Netflix profile"))
        self.run_plan("use profile 3 on Prime Video")
        self.assertEqual(self.store.get("prime"), {"name": "", "place": 3})
        self.assertIn("profile 3", self.run_plan("what's my Prime Video profile"))
        self.run_plan("forget my Netflix profile")
        self.assertIsNone(self.store.get("netflix"))
        self.assertIn("No Netflix profile is saved", self.run_plan("what's my Netflix profile"))

    def test_kids_is_never_saved(self):
        self.assertIn("Kids", self.run_plan("set my Netflix profile to Kids"))
        self.assertIsNone(self.store.get("netflix"))

    def test_change_asks(self):
        self.store.put("netflix", "Arjun", 1)
        q = self.run_plan("change my default Netflix profile")
        self.assertIsInstance(q, tools.Question)
        self.assertIn("I use Arjun (profile 1) on Netflix now", q.text)
        self.assertIn("I'll pick profile 2", q.on_answer("number 2"))
        self.assertEqual(self.store.get("netflix"), {"name": "", "place": 2})
        q = self.run_plan("change my default Netflix profile")
        self.assertIn("I'll ask you", q.on_answer("ask me next time"))
        self.assertIsNone(self.store.get("netflix"))
        q = self.run_plan("change my Hotstar profile")
        q.on_answer("Mom")
        self.assertEqual(self.store.get("hotstar")["name"], "Mom")
        self.assertIsNone(q.on_answer("pause the video"))

    def test_off_says_so(self):
        with mock.patch.object(P, "_ON", False):
            self.assertIn("aren't set up", self.run_plan("what's my Netflix profile"))

    def test_cards_match_their_phrases(self):
        for card in P.COMMANDS:
            for said in card["say"]:
                got = P.parse(said)
                self.assertEqual(got and got[0], card["action"], said)
                for dash in (chr(0x2014), chr(0x2013)):         # no long dashes
                    self.assertNotIn(dash, said + card["does"])

    def test_wired_in(self):
        self.assertIn("profiles", extras.MODULES)
        for later in ("streaming_flow", "fastlane", "appletv"):
            self.assertLess(extras.MODULES.index("profiles"), extras.MODULES.index(later))
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.profiles"], P.ACTIONS)
        self.assertIn("stream_profile", catalog.all_actions())

    def test_store_survives_a_bad_file(self):
        self.path.write_text("{not json", encoding="utf-8")
        s = P.Store(self.path)
        s.load()
        self.assertIsNone(s.get("netflix"))

# ---- the flows ------------------------------------------------------------------------------


# ---- the review fixes (2026-11-22) ------------------------------------------------------

class ReviewOne(unittest.TestCase):
    """1: "one" means place 1."""

    def test_one_is_place_one(self):
        for said in ("One.", "profile one", "number one", "one", "Profile One please"):
            self.assertEqual(P.parse_choice(said), ("place", 1), said)
        self.assertEqual(P.parse_choice("the second one"), ("place", 2))
        self.assertEqual(P.parse_choice("the last one"), ("place", -1))
        for said in ("use profile one on netflix", "set my netflix profile to one",
                     "use profile number one on Netflix"):
            self.assertEqual(P.parse(said)[1]["place"], 1, said)


class ReviewWords(Base):
    """5: "to", "do it", junk who-words, "the last one"."""

    def test_to_and_tom(self):
        self.assertEqual(P.parse_choice("to"), ("place", 2))
        self.assertEqual(P.parse_choice("Tom"), ("name", "Tom"))
        self.assertEqual(P.parse_choice("too"), ("place", 2))
        self.assertIsNone(P.parse_choice("do it"))

    def test_junk_profile_words_go_to_claude(self):
        for said in ("use another profile on netflix", "use a different profile on netflix",
                     "use the right profile on netflix", "use the main profile on netflix",
                     "use my own profile on netflix", "pick your profile on netflix",
                     "set my netflix profile to me", "use the same profile on netflix"):
            self.assertIsNone(P.parse(said), said)


# ---- 2026-11-27: every Netflix path picks his saved profile -----------------------------------


if __name__ == "__main__":
    unittest.main()
