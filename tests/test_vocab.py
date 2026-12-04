"""His name dictionary (jarvis/vocab.py, design note / 04:05: "Wispr Flow has
this dictionary thing where you upload a lot of names and it can pick from that ... both
in the local model and Eleven Labs").

Made-up dictionaries in temp files only: nothing here reads data/, opens a socket, starts
Whisper, touches Brave / Spotify or the network. Deterministic and fast."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import brain, scribe, tools, vocab

DATA = {
    "updated": "2026-11-18 06:30",
    "youtube_channels": [
        {"name": "Think School", "handle": "@ThinkSchool"},
        {"name": "CarryMinati", "handle": "@CarryMinati"},
        {"name": "Seedhe Maut", "handle": "@SeedheMaut"},
        {"name": "THE FINALS", "handle": "@THEFINALS"},
        {"name": "NadeKing", "handle": "@NadeKing"},
        {"name": "PolyMatter", "handle": "@PolyMatter"},
        {"name": "PlayStation", "handle": "@PlayStation"},
        {"name": "Dr. Nate", "handle": "@DrNate"},
        {"name": "Enigma", "handle": "@Enigma"},
        {"name": "KSI", "handle": "@KSI"},
        {"name": "dima_aimbots", "handle": "@dima_aimbots"},
        {"name": "KSI+", "handle": "@KSIplus"},
    ],
    "spotify_top": [{"title": "Kesariya (From \"Brahmastra\")", "artists": ["Pritam",
                                                                           "Arijit Singh"]}],
    "spotify_recent": [{"title": "Tum Hi Ho", "artists": ["Arijit Singh"]}],
    "spotify_artists": ["Pritam", "Arijit Singh"],
}
NAMES = ["Angry Ginge", "Sidhe Maut", "Modern Family"]

# His ordinary sentences and commands without names (from his recordings and command
# log, 2026-11-18): none may gain a name.
TALK = ["The Davis Cup Final is on tonight.", "Hey, are you coming to Nandenong?",
        "Close the current tab on Brave.", "Play something good on YouTube.",
        "I'm gonna open my F drive.", "page has been turned on captions and make it full screen",
        "terminate", "Hey Jarvis, please, I'm Don Toliver.", "HRBs play Modern Family on Netflix.",
        "set the speed to one and a half", "what time is it", "switch the speaker to my headphones"]


class Temp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "vocab.json"
        self.path.write_text(json.dumps(DATA), encoding="utf-8")
        for p in (mock.patch.object(vocab, "PATH", self.path),):
            p.start()
            self.addCleanup(p.stop)
        vocab._cache.update(key=None, data={})
        vocab._entry_cache.clear()
        vocab._match_cache.clear()
        was = vocab.enabled()
        vocab.enable(True)
        self.addCleanup(vocab.enable, was)
        self.ents = vocab.entries(None, NAMES)


class Spoken(Temp):
    def test_how_names_are_said(self):
        self.assertEqual(vocab.spoken("CarryMinati"), "Carry Minati")
        self.assertEqual(vocab.spoken("dima_aimbots"), "dima aimbots")
        self.assertEqual(vocab.spoken('Kesariya (From "Brahmastra")'), "Kesariya")
        self.assertEqual(vocab.spoken("KSI+"), "KSI")
        self.assertEqual(vocab.spoken("Dr. Nate"), "Doctor Nate")
        self.assertEqual(vocab.spoken("Drake"), "Drake")

    def test_entries_his_names_first_then_apps_channels_artists_songs(self):
        kinds = [e.kind for e in self.ents]
        self.assertEqual([e.name for e in self.ents[:3]], NAMES)
        self.assertIn("app", kinds)
        self.assertIn("YouTube channel", kinds)
        self.assertIn("artist", kinds)
        kes = [e for e in self.ents if e.spoken == "Kesariya"][0]
        self.assertEqual(kes.kind, "song by Pritam, Arijit Singh")
        # KSI and KSI+ are said the same: one entry.
        self.assertEqual(sum(e.spoken == "KSI" for e in self.ents), 1)

    def test_missing_or_broken_file_is_an_empty_dictionary(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(vocab.load(), {})
        self.path.unlink()
        self.assertEqual(vocab.load(), {})
        self.assertEqual([e.kind for e in vocab.entries(None, [])],
                         ["app"] * len(vocab.APP_NAMES))

    def test_file_is_read_again_when_it_changes(self):
        self.assertEqual(len(vocab.load()["youtube_channels"]), len(DATA["youtube_channels"]))
        d = dict(DATA, youtube_channels=[{"name": "Fireship", "handle": "@Fireship"},
                                         {"name": "Mark Rober", "handle": "@MarkRober"}])
        self.path.write_text(json.dumps(d), encoding="utf-8")
        self.assertEqual(len(vocab.load()["youtube_channels"]), 2)


class Matching(Temp):
    def names(self, text):
        return [m.entry.name for m in vocab.matches(text, self.ents)]

    def test_his_misheard_names_are_found(self):
        self.assertIn("Angry Ginge", self.names(
            "Hey guys, I always search YouTube for angry change highlights."))
        self.assertIn("Think School", self.names("open things school on youtube"))
        self.assertIn("Kesariya", self.names("K. Jarvis, play Kesar Yabai and Jeet Singh"))
        self.assertIn("Wispr Flow", self.names("Hey Jarvis, open Whisper Flow."))
        self.assertIn("ElevenLabs", self.names("Resume 11 labs"))

    def test_ordinary_talk_never_gains_a_name(self):
        for t in TALK:
            found = [m for m in vocab.candidates([t], NAMES)
                     if m.entry.name not in ("Don Toliver", "Modern Family")]
            self.assertEqual(found, [], t)

    def test_short_names_only_when_said_exactly(self):
        self.assertEqual(self.names("this is a kiss"), [])
        self.assertIn("KSI", self.names("play the new KSI video"))

    def test_fast_enough_for_every_command(self):
        import time
        many = [vocab.Entry(f"Channel {i} Name", "YouTube channel", f"Channel {i} Name")
                for i in range(400)]
        t0 = time.perf_counter()
        vocab.matches("Hey guys, I always search YouTube for angry change highlights.",
                      self.ents + many)
        self.assertLess(time.perf_counter() - t0, 0.5)


class Rewrite(Temp):
    def test_misheard_names_written_the_dictionarys_way(self):
        self.assertEqual(vocab.rewrite("search YouTube for angry change highlights.",
                                       self.ents)[0],
                         "search YouTube for Angry Ginge highlights.")
        self.assertEqual(vocab.rewrite("Resume 11 labs", self.ents)[0], "Resume ElevenLabs")
        self.assertEqual(vocab.rewrite("Hey, Jarvis. Open Whisper Flow.", self.ents)[0],
                         "Hey, Jarvis. Open Wispr Flow.")

    def test_a_name_already_spelled_right_stays(self):
        # His "Sidhe Maut" is an entry; the channel "Seedhe Maut" sounds alike.
        self.assertEqual(vocab.rewrite("Hey, Jarvis, play Sidhe Maut.", self.ents)[0],
                         "Hey, Jarvis, play Sidhe Maut.")
        self.assertEqual(vocab.rewrite("open Think School", self.ents)[0],
                         "open Think School")

    def test_talk_is_left_alone(self):
        for t in TALK:
            self.assertEqual(vocab.rewrite(t, self.ents)[0], t)


class Library(Temp):
    def test_whole_list_within_elevenlabs_limits(self):
        lib = vocab.library(NAMES, extra=["Jarvis", "Spotify"])
        self.assertEqual(lib[:2], ["Jarvis", "Spotify"])
        for n in ("Angry Ginge", "Think School", "CarryMinati", "Carry Minati", "Kesariya",
                  "Arijit Singh", "Wispr Flow"):
            self.assertIn(n, lib)
        self.assertEqual(len(lib), len({t.lower() for t in lib}))
        self.assertTrue(all(0 < len(t) <= 50 for t in lib))
        with mock.patch.object(vocab, "LIBRARY_MAX", 5):
            self.assertEqual(len(vocab.library(NAMES)), 5)
        long = dict(DATA, youtube_channels=[{"name": "x" * 60, "handle": "@x"}])
        self.assertNotIn("x" * 60, vocab.library([], data=long))

    def test_scribe_library_only_when_enabled(self):
        sc = scribe.Scribe({"cloud": "elevenlabs"}, key="sk_test", session=mock.Mock(),
                           connect=mock.Mock(side_effect=AssertionError("no socket")))
        mem = SimpleNamespace(known_names=lambda: NAMES)
        lib = sc.library(mem)
        self.assertIn("Angry Ginge", lib)
        self.assertIn("WhatsApp", lib)
        vocab.enable(False)
        self.assertEqual(sc.library(mem), [])
        vocab.enable(True)
        self.assertEqual(scribe.Scribe({"cloud_library": False}, key="k",
                                       session=mock.Mock()).library(mem), [])


class LiveLibrary(Temp):
    """The live session sends the library in the first audio message of each socket."""

    def setUp(self):
        super().setUp()
        from tests import test_scribe_live as tl
        self.tl = tl
        guard = mock.patch.object(scribe, "ws_connect",
                                  side_effect=AssertionError("a real socket"))
        guard.start()
        self.addCleanup(guard.stop)
        self.server = tl.FakeServer()
        spend = scribe.spend
        d = self.path.parent
        for p in (mock.patch.object(scribe, "find_key", return_value=""),
                  *(mock.patch.object(spend, n, getattr(spend, n))
                    for n in ("LEDGER", "STATE", "COMMAND_LOG"))):
            p.start()
            self.addCleanup(p.stop)
        spend.enable({"usd_to_inr": 88}, ledger=d / "spend.jsonl",
                     state=d / "spend_state.json", command_log=d / "command_log.jsonl",
                     notify=lambda *a: None)
        self.addCleanup(spend.disable)

    def make(self, **cfg):
        return scribe.Scribe(dict(self.tl.CFG, **cfg), key=self.tl.KEY, session=mock.Mock(),
                             connect=self.server.connect)

    def run_call(self, sc):
        call = sc.open_live(SimpleNamespace(known_names=lambda: NAMES))
        for _ in range(4):
            call.feed(self.tl.block())
        call.finish()
        self.assertTrue(call.wait(self.tl.WAIT))
        call.close()
        self.assertTrue(self.tl.wait_for(lambda: not call._thread.is_alive()))
        return call

    def test_first_message_only(self):
        call = self.run_call(self.make())
        self.assertEqual(call.text, self.tl.REPLY)
        sent = self.server.sockets[0].sent
        self.assertIn("keyterm_library", sent[0])
        self.assertIn("Angry Ginge", sent[0]["keyterm_library"])
        self.assertIn("Think School", sent[0]["keyterm_library"])
        self.assertTrue(all("keyterm_library" not in m for m in sent[1:]))
        # The library is the whole list; the URL's keyterms stay within 50 x 20.
        self.assertLessEqual(len(call.terms), 50)

    def test_off_sends_none(self):
        self.run_call(self.make(cloud_library=False))
        self.assertTrue(all("keyterm_library" not in m for m in self.server.sockets[0].sent))

    def test_a_refused_library_is_dropped_for_next_time(self):
        def refuse(ws, m):
            if "keyterm_library" in m:
                ws.push({"message_type": "input_error",
                         "error": "keyterm_library exceeds the limits"})
        self.server.on_audio = refuse
        sc = self.make()
        call = sc.open_live(SimpleNamespace(known_names=lambda: NAMES))
        call.feed(self.tl.block())
        self.assertTrue(call.wait(self.tl.WAIT))
        self.assertIsNotNone(call.error)
        call.close()
        self.assertTrue(sc._no_library)
        self.assertFalse(sc._no_terms)
        self.server.on_audio = None
        self.run_call(sc)
        self.assertTrue(all("keyterm_library" not in m for m in self.server.sockets[-1].sent))


class FakeWhisper:
    def __init__(self, again):
        self.again = again
        self.calls = []

    def transcribe(self, audio, timeout=None, language=None, prompt=""):
        self.calls.append(prompt)
        return self.again


class SecondPass(Temp):
    AUDIO = np.zeros(1600, np.float32)
    MEM = SimpleNamespace(known_names=lambda: NAMES)

    def test_misheard_name_heard_again_with_only_close_names(self):
        wh = FakeWhisper("play kesariya by arijit singh on spotify")
        text, prompt = vocab.second_pass(wh, self.AUDIO, "play Kesar Yabai and Jeet Singh",
                                         self.MEM)
        self.assertEqual(text, "play kesariya by arijit singh on spotify")
        self.assertEqual(wh.calls, [prompt])
        self.assertIn("Kesariya", prompt)
        self.assertLessEqual(len(prompt.split(",")), 3)

    def test_worse_or_prompt_echo_is_kept_out(self):
        first = "and open whisper flow"
        for again in ("and openPrFlo", "Wispr Flow", ""):
            text, prompt = vocab.second_pass(FakeWhisper(again), self.AUDIO, first, self.MEM)
            self.assertEqual((text, prompt), (first, ""), again)

    def test_no_second_pass_for_talk_names_spelled_right_or_when_off(self):
        for t in TALK + ["open Think School on YouTube"]:
            wh = FakeWhisper("x")
            self.assertEqual(vocab.second_pass(wh, self.AUDIO, t, self.MEM), (t, ""))
            self.assertEqual(wh.calls, [], t)
        wh = FakeWhisper("Angry Ginge")
        cfg = {"stt": {"vocab": {"whisper_second_pass": False}}}
        t = "search for angry change"
        self.assertEqual(vocab.second_pass(wh, self.AUDIO, t, self.MEM, cfg), (t, ""))
        vocab.enable(False)
        self.assertEqual(vocab.second_pass(wh, self.AUDIO, t, self.MEM), (t, ""))
        self.assertEqual(wh.calls, [])

    def test_a_failing_whisper_never_raises(self):
        wh = mock.Mock()
        wh.transcribe.side_effect = RuntimeError("down")
        t = "search for angry change"
        self.assertEqual(vocab.second_pass(wh, self.AUDIO, t, self.MEM), (t, ""))


class BrainSees(Temp):
    def decide(self, text, alt=None):
        b = brain.Brain.__new__(brain.Brain)
        b.cfg = {}
        seen = {}

        def ask(prompt, t, **kw):
            seen.update(prompt=prompt, text=t, **kw)
            return "ignore", {}
        b._ask_model = ask
        mem = SimpleNamespace(known_names=lambda: NAMES, names_for_prompt=lambda: NAMES,
                              as_prompt=lambda: "(nothing saved yet)")
        b.decide(text, mem, alt=alt)
        return seen

    def test_misheard_name_fixed_and_dictionary_line(self):
        seen = self.decide("search YouTube for angry change highlights",
                           alt="search on YouTube for Andre Ginge highlight")
        self.assertEqual(seen["text"], "search YouTube for Angry Ginge highlights")
        self.assertEqual(seen["second"], "search on YouTube for Angry Ginge highlight")
        self.assertIn("Names from the user's own dictionary", seen["prompt"])
        self.assertIn("Angry Ginge", seen["known"])

    def test_talk_unchanged_and_no_line(self):
        seen = self.decide("The Davis Cup Final is on tonight.")
        self.assertEqual(seen["text"], "The Davis Cup Final is on tonight.")
        self.assertNotIn("own dictionary", seen["prompt"])

    def test_off_is_untouched(self):
        vocab.enable(False)
        seen = self.decide("search YouTube for angry change highlights")
        self.assertEqual(seen["text"], "search YouTube for angry change highlights")
        self.assertNotIn("own dictionary", seen["prompt"])


class Subscriptions(Temp):
    def test_his_channel_wins_without_asking_youtube(self):
        self.assertEqual(vocab.subscribed_channel("things school")["handle"], "@ThinkSchool")
        self.assertIsNone(vocab.subscribed_channel("how to make paneer tikka"))
        self.assertIsNone(vocab.subscribed_channel("play the latest video"))
        with mock.patch.object(tools.requests, "get",
                               side_effect=AssertionError("no network")):
            self.assertEqual(tools._youtube_channel("things school"),
                             "https://www.youtube.com/@ThinkSchool/videos")

    def test_off_asks_youtube_as_before(self):
        vocab.enable(False)
        self.assertIsNone(vocab.subscribed_channel("things school"))
        r = SimpleNamespace(text="<html>nothing</html>")
        with mock.patch.object(tools.requests, "get", return_value=r) as get:
            self.assertIsNone(tools._youtube_channel("things school"))
        get.assert_called_once()


# His Spotify songs and artists (2026-11-18 10:45): many titles are plain English.
MUSIC = dict(DATA, spotify_top=DATA["spotify_top"] + [
    {"title": "Like That", "artists": ["Future", "Metro Boomin"]},
    {"title": "Life Is Good (feat. Drake)", "artists": ["Future", "Drake"]},
    {"title": "Money Trees", "artists": ["Kendrick Lamar"]},
    {"title": "I Feel It Coming", "artists": ["The Weeknd", "Daft Punk"]},
    {"title": "Drive", "artists": ["The Weeknd"]},
    {"title": "reincarnated", "artists": ["Kendrick Lamar"]},
    {"title": "Nanchaku", "artists": ["Seedhe Maut", "MC STAN"]},
    {"title": "Blood In Your Eyes (from GTAVI: The Album)", "artists": ["Tove Lo"]}],
    spotify_artists=DATA["spotify_artists"] + [
        "Future", "Metro Boomin", "Drake", "Kendrick Lamar", "The Weeknd", "Daft Punk",
        "MC STAN", "Tove Lo", "Lil Keed", "Juice WRLD"],
    youtube_channels=DATA["youtube_channels"] + [{"name": "juicy", "handle": "@juicy"}])

MUSIC_TALK = ["I like that", "life is good", "money trees", "I feel it coming",
              "I'm gonna open my F drive.", "the future is here",
              "But if you were sleeping on the sofa, why were you running around? Terminate.",
              "Hey Jarvis, play my liked songs on shuffle.", "Hey Jarvis, play my light songs."]


class Music(Temp):
    def setUp(self):
        super().setUp()
        self.music = vocab.entries(MUSIC, NAMES)

    def names(self, text):
        return {m.entry.name for m in vocab.matches(text, self.music)
                if vocab.is_music(m.entry)}

    def test_talk_with_song_titles_gains_no_song_or_artist(self):
        for t in MUSIC_TALK:
            self.assertEqual(self.names(t), set(), t)
            self.assertEqual(vocab.rewrite(t, self.music)[0], t, t)

    def test_music_requests_find_his_songs_and_artists(self):
        self.assertTrue({"Like That", "Future"} <= self.names("play like that by future"))
        self.assertIn("Money Trees", self.names("play money trees on spotify"))
        self.assertIn("Blood In Your Eyes", self.names("Leave blood in your eyes on my Spotify."))
        self.assertIn("Nanchaku", self.names("nanchaku chala do"))
        self.assertEqual(vocab.rewrite("play nan chakku", self.music)[0], "play Nanchaku")
        self.assertEqual(vocab.rewrite("play the weekend", self.music)[0], "play The Weeknd")

    def test_a_near_miss_needs_more_for_a_song(self):
        self.assertNotIn("reincarnated", self.names("play running around"))

    def test_a_better_match_is_never_rewritten_inside(self):
        self.assertEqual(vocab.rewrite("play juice world", self.music)[0],
                         "play Juice WRLD")

    def test_names_and_channels_need_no_music_words(self):
        self.assertIn("Think School", [m.entry.name for m in vocab.matches(
            "open things school on youtube", self.music)])

    def test_library_has_every_song_within_limits(self):
        many = dict(MUSIC, spotify_recent=[
            {"title": f"Song number {i} " + "x" * (i % 60), "artists": [f"Artist {i}"]}
            for i in range(700)])
        lib = vocab.library(NAMES, data=many)
        self.assertIn("Money Trees", lib)
        self.assertIn("Lil Keed", lib)
        self.assertTrue(all(0 < len(t) <= vocab.LIBRARY_CHARS for t in lib))
        self.assertLessEqual(len(lib), vocab.LIBRARY_MAX)
        self.assertLessEqual(sum(len(t.encode()) + 4 for t in lib), vocab.LIBRARY_BYTES)

    def test_banded_distance_is_the_full_distance_up_to_k(self):
        import random
        from jarvis import soundalike
        r = random.Random(7)
        for _ in range(3000):
            a = "".join(r.choice("PTKSNR") for _ in range(r.randint(0, 9)))
            b = "".join(r.choice("PTKSNR") for _ in range(r.randint(0, 9)))
            k = r.randint(0, 6)
            d = soundalike._lev(a, b)
            self.assertEqual(vocab._lev_within(a, b, k), d if d <= k else k + 1, (a, b, k))

    def test_still_fast_with_his_songs(self):
        import time
        many = dict(MUSIC, spotify_recent=[
            {"title": f"Title {i} Words", "artists": [f"Singer {i}"]} for i in range(450)])
        ents = vocab.entries(many, NAMES)
        t0 = time.perf_counter()
        vocab.matches("Hey Jarvis, play the latest song by Arijit Singh on Spotify", ents)
        vocab.matches("Hey guys, I always search YouTube for angry change highlights.", ents)
        self.assertLess(time.perf_counter() - t0, 0.5)


class Refresh(unittest.TestCase):
    """scripts/refresh_vocab.py's file handling (the UI reading needs the real apps)."""

    def test_merge_keeps_failed_sections_and_lists_artists(self):
        import importlib.util
        root = Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location("refresh_vocab",
                                                      root / "scripts" / "refresh_vocab.py")
        rv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rv)
        old = {"youtube_channels": [{"name": "A", "handle": "@a"}], "spotify_recent": []}
        new = {"youtube_channels": [],
               "spotify_recent": [{"title": "Song", "artists": ["X", "Y"], "pos": 1}],
               "spotify_top": [{"title": "Top", "artists": ["x", "Z"], "pos": 1}]}
        out = rv.merge(old, new)
        self.assertEqual(out["youtube_channels"], old["youtube_channels"])
        self.assertEqual(out["spotify_artists"], ["x", "Z", "Y"])
        self.assertIn("updated", out)


if __name__ == "__main__":
    unittest.main()
