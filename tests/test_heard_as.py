"""His mishearings learnt from his logs (scripts/mine_heard_as.py -> data/vocab.json
"heard_as") and glued words split back (jarvis.vocab.split_glued, 2026-11-21).

Made-up dictionaries and log rows in temp files only: nothing reads data/, opens a
socket, starts Whisper or touches a window. Deterministic and fast."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, vocab

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("mine_heard_as",
                                               ROOT / "scripts" / "mine_heard_as.py")
mha = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mha)

HEARD_AS = {"entries": [
    {"name": "Claude", "kind": "app", "heard": ["cloud", "clod", "claud"]},
    {"name": "Liked Songs", "kind": "Spotify", "heard": ["live songs", "line songs"]},
    {"name": "Kesariya", "kind": "Spotify", "heard": ["case area"]},
    {"name": "Ankit Chakraborty", "kind": "WhatsApp contact",
     "heard": ["anket chakraborty"]},
    {"name": "Pair my Telegram", "kind": "command he gave", "heard": ["where my telegram"]},
]}
DATA = {"youtube_channels": [{"name": "Think School", "handle": "@ThinkSchool"},
                             {"name": "PlayStation", "handle": "@PlayStation"},
                             {"name": "OpenTable", "handle": "@OpenTable"}],
        "spotify_top": [], "spotify_recent": [], "spotify_artists": [],
        "heard_as": HEARD_AS}


class Temp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "vocab.json"
        self.path.write_text(json.dumps(DATA), encoding="utf-8")
        p = mock.patch.object(vocab, "PATH", self.path)
        p.start()
        self.addCleanup(p.stop)
        vocab._cache.update(key=None, data={})
        vocab._entry_cache.clear()
        vocab._match_cache.clear()
        was = vocab.enabled()
        vocab.enable(True)
        self.addCleanup(vocab.enable, was)
        self.ents = vocab.entries(None, [])


class Glued(Temp):
    def test_command_word_glued_to_a_name_is_split(self):
        self.assertEqual(vocab.split_glued("OpenSportify."), "Open Sportify.")
        self.assertEqual(vocab.split_glued("Payeer, myTelegram."), "Payeer, my Telegram.")
        self.assertEqual(vocab.split_glued("OpenAsha Raos Chat"), "Open Asha Raos Chat")

    def test_real_words_and_his_glued_names_stay(self):
        for t in ("OpenAI is a company", "I opened it", "open the window", "PlayStation",
                  "my mother", "Openness", "MySQL"):
            self.assertEqual(vocab.split_glued(t, self.ents), t)
        self.assertEqual(vocab.split_glued("open OpenTable", self.ents), "open OpenTable")

    def test_rewrite_splits_then_snaps_the_name(self):
        self.assertEqual(vocab.rewrite("OpenSportify.", self.ents)[0], "Open Spotify.")
        self.assertEqual(vocab.rewrite("OpenCloud.", self.ents)[0], "Open Cloud.")
        self.assertEqual(vocab.rewrite("The Davis Cup Final is on tonight.", self.ents)[0],
                         "The Davis Cup Final is on tonight.")


class Hints(Temp):
    def test_learnt_mishearings_become_hints_never_rewrites(self):
        found = vocab.heard_as("Press enter on cloud.")
        self.assertEqual([(m.heard, m.entry.name) for m in found], [("cloud", "Claude")])
        self.assertTrue(found[0].entry.kind.endswith(vocab.LEARNED))
        self.assertEqual(vocab.rewrite("Press enter on cloud.", self.ents)[0],
                         "Press enter on cloud.")

    def test_glued_and_case_and_numbers(self):
        self.assertEqual(vocab.heard_as("OpenClod.")[0].entry.name, "Claude")
        self.assertEqual(vocab.heard_as("Text Anket Chakraborty hi")[0].entry.name,
                         "Ankit Chakraborty")

    def test_songs_only_when_the_words_talk_about_music(self):
        self.assertEqual(vocab.heard_as("Play my live songs on shuffle.")[0].entry.name,
                         "Liked Songs")
        self.assertEqual(vocab.heard_as("Play case area on Spotify")[0].entry.name,
                         "Kesariya")
        self.assertEqual(vocab.heard_as("the case area of the building"), [])

    def test_no_hint_when_heard_right_or_not_there(self):
        self.assertEqual(vocab.heard_as("Open Claude on the second monitor"), [])
        self.assertEqual(vocab.heard_as("It's cloudy outside"), [])
        self.assertEqual(vocab.heard_as(""), [])

    def test_no_heard_as_section_means_no_hints(self):
        self.assertEqual(vocab.heard_as("open cloud", {"youtube_channels": []}), [])
        self.assertEqual(vocab.heard_as("open cloud", {"heard_as": {"entries": "x"}}), [])
        self.assertEqual(vocab.learned({"heard_as": {"entries": [{"name": "x"}]}}), [])

    def test_candidates_line_and_no_whisper_second_pass(self):
        found = vocab.candidates(["Press enter on cloud.", "Press enter on clod."])
        self.assertEqual([m.entry.name for m in found], ["Claude"])
        line = vocab.prompt_line(found)
        self.assertIn('Claude (app, misheard like this on his mic before; heard as "cloud")',
                      line)
        self.assertEqual(vocab.whisper_prompt(found), "")

    def test_library_has_his_apps_and_learnt_names_not_commands(self):
        lib = vocab.library([], extra=["Jarvis"])
        self.assertEqual(lib[0], "Jarvis")
        for t in ("Claude", "Telegram", "Liked Songs", "Ankit Chakraborty"):
            self.assertIn(t, lib)
        self.assertNotIn("Pair my Telegram", lib)

    def test_claude_and_telegram_never_snap_english_words(self):
        for t in ("open clad", "text Claudia", "send a telegrams", "read the Telegraph",
                  "upload it to the cloud"):
            self.assertEqual(vocab.rewrite(t, self.ents)[0], t)


class BrainSees(Temp):
    def test_the_brain_gets_the_hint(self):
        b = brain.Brain.__new__(brain.Brain)
        b.cfg = {}
        seen = {}

        def ask(prompt, t, **kw):
            seen.update(prompt=prompt, text=t, **kw)
            return "ignore", {}
        b._ask_model = ask
        mem = SimpleNamespace(known_names=lambda: [], names_for_prompt=lambda: [],
                              as_prompt=lambda: "(nothing saved yet)")
        b.decide("OpenCloud.", mem, alt="Open clod")
        self.assertEqual(seen["text"], "Open Cloud.")
        self.assertIn("Claude (app, misheard like this on his mic before", seen["prompt"])


def r(cid, **h):
    base = {"id": cid, "after": h.pop("after", None)}
    base.update({k: h.get(k, "") for k in ("scribe", "whisper", "parakeet", "streaming")})
    return base


def c(cid, tool, outcome="done", **args):
    return {"audio": cid, "tool": tool, "args": args, "outcome": outcome}


class Miner(unittest.TestCase):
    def test_cross_hearing_and_tool_evidence(self):
        rows = [r("20261121-100000-001", scribe="Open Claude.", whisper="Open cloud."),
                r("20261121-100100-002", scribe="Press enter on Claude.",
                  whisper="Press enter on cloud."),
                r("20261121-100200-003", scribe="OpenClod.", whisper="Open cloud.")]
        cmds = [c(rows[0]["id"], "open_app", name="Claude"),
                c(rows[1]["id"], "screen_task", goal="Press Enter on Claude", app="Claude"),
                c(rows[2]["id"], "open_app", name="Claude")]
        res = mha.mine(rows, cmds, [])
        claude = [e for e in res["entries"] if e["name"] == "Claude"][0]
        self.assertEqual(claude["seen"]["cloud"], 3)
        self.assertEqual(claude["kind"], "app")

    def test_counter_evidence_drops_a_form(self):
        rows = [r("20261121-100000-001", scribe="Open Claude.", whisper="Open cloud."),
                r("20261121-100100-002", scribe="Open Claude.", whisper="Open cloud."),
                r("20261121-110000-003", scribe="Search cloud storage prices",
                  whisper="Search cloud storage prices")]
        cmds = [c(rows[0]["id"], "open_app", name="Claude"),
                c(rows[1]["id"], "open_app", name="Claude"),
                c(rows[2]["id"], "web_search", query="cloud storage prices")]
        self.assertEqual(mha.mine(rows, cmds, [])["entries"], [])

    def test_said_again_with_another_name_marks_the_first_misheard(self):
        rows = [r("20261121-100000-001", scribe="OpenCloud.", whisper="Open Cloud"),
                r("20261121-100018-002", scribe="Open Claude.", whisper="Open cloud.",
                  after="20261121-100000-001")]
        cmds = [c(rows[0]["id"], "open_app", name="OneDrive"),
                c(rows[1]["id"], "open_app", name="Claude")]
        res = mha.mine(rows, cmds, [])
        self.assertEqual([e["name"] for e in res["entries"]], ["Claude"])
        self.assertEqual(res["entries"][0]["seen"]["cloud"], 2)

    def test_the_broken_mic_period_is_left_out(self):
        rows = [r("20261120-170000-001", scribe="Open Claude.", whisper="Open cloud."),
                r("20261120-171000-002", scribe="Open Claude.", whisper="Open cloud.")]
        cmds = [c(x["id"], "open_app", name="Claude") for x in rows]
        self.assertEqual(mha.mine(rows, cmds, [])["entries"], [])

    def test_precision_rules(self):
        self.assertFalse(mha.keep_form("the", "Claude", 5))            # filler
        self.assertFalse(mha.keep_form("play", "Spotify", 5))          # ordinary word
        self.assertFalse(mha.keep_form("breaking", "Breaking Bad", 3))  # part, not misheard
        self.assertFalse(mha.keep_form("song by honey singh", "Insomniac Honey Singh", 3))
        self.assertFalse(mha.keep_form("sportify", "Spotify", 1, in_dictionary=False))
        self.assertTrue(mha.keep_form("sportify", "Spotify", 1, in_dictionary=True))
        self.assertTrue(mha.keep_form("cloud", "Claude", 2))
        self.assertTrue(mha.keep_form("live songs", "Liked Songs", 2))

    def test_check_counts_hints_on_later_days(self):
        rows = [r("20261119-100000-001", scribe="Open Claude.", whisper="Open cloud."),
                r("20261119-110000-002", scribe="Open Claude.", whisper="Open cloud."),
                r("20261121-100000-003", scribe="Open Claude.", whisper="open cloud")]
        cmds = [c(x["id"], "open_app", name="Claude") for x in rows]
        res = mha.check(rows, cmds, [])
        self.assertEqual((res["later_days"]["right"], res["later_days"]["wrong"]), (1, 0))
        self.assertEqual(res["all"]["wrong"], 0)

    def test_names_meant_from_arguments(self):
        cmd = {"tool": "steps", "args": {"steps": [
            {"tool": "media", "args": {"action": "pause", "app": "netflix"}},
            {"tool": "open_app", "args": {"name": "Claude"}},
            {"tool": "window", "args": {"app": "Asha Rao chat"}}]}}
        self.assertEqual(mha.names_meant(cmd), [("Netflix", "app"), ("Claude", "app")])
        self.assertEqual(mha.names_meant({"tool": "spotify_play", "args": {
            "query": "my liked songs", "kind": "playlist"}}), [("Liked Songs", "Spotify")])


if __name__ == "__main__":
    unittest.main()
