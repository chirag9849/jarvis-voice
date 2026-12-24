"""jarvis.learnlocal: the confirmed store, memorized commands, routing to the local
model, training exports and the progress line. A made-up data folder in a temp
directory: never data/, no network, no models, no Claude."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from jarvis import learnlocal

T0 = datetime(2026, 11, 17, 21, 0, 0)
SURE = {"stock": 0.41, "personal": 0.9, "voice": 0.7, "echo": "voice"}
UNSURE = {"stock": 0.03, "personal": 0.97, "voice": 0.7, "echo": "voice"}
YT_PLAYING = ("Right now: Playing: YouTube in Brave (SIDEMEN FIRST TO ESCAPE THE MANSION). "
              "Spotify is closed. In front: Brave (YouTube), SIDEMEN FIRST TO ESCAPE THE "
              "MANSION.")
NF_PAUSED = "Right now: Paused: Netflix in Brave. Spotify is closed. In front: Claude, Claude."


def at(sec, ms=0):
    t = T0 + timedelta(seconds=sec)
    return t.strftime("%Y-%m-%d %H:%M:%S") + (f",{ms:03d}" if ms is not None else "")


def ts(sec):
    return (T0 + timedelta(seconds=sec)).timestamp()


class Builder:
    """Writes a command log, a jarvis.log and a voice log the way the app does."""

    def __init__(self):
        self.rows, self.lines, self.voice = [], [], []
        self.n = 0

    def command(self, sec, heard, tool, args, local=None, claude=None, ok=(), heard_2=None,
                context=YT_PLAYING, wake=SURE, outcome="done", scribe=None, whisper=None,
                answering=None, brain="claude"):
        self.n += 1
        cid = (T0 + timedelta(seconds=sec)).strftime("%Y%m%d-%H%M%S") + f"-{self.n:03d}"
        self.rows.append({"t": at(sec, None), "heard": heard, "answering": answering,
                          "heard_2": heard if heard_2 is None else heard_2, "audio": cid,
                          "wake": wake, "context": context, "model_ms": 900, "brain": brain,
                          "tool": tool, "args": args, "source": "model", "outcome": outcome})
        self.lines.append(f"{at(sec + 1)} INFO final {heard!r} (150 ms)")
        if local is not False:
            self.lines.append(f"{at(sec + 1, 600)} INFO model 600 ms: "
                              + json.dumps(local or {"tool": tool, "args": args}))
        if claude is not False:
            self.lines.append(f"{at(sec + 2)} INFO claude 1700 ms: "
                              + json.dumps(claude or {"tool": tool, "args": args}))
        self.lines.append(f"{at(sec + 2, 1)} INFO heard {heard!r} -> {tool} {args!r} (model)")
        for k, line in enumerate(ok):
            self.lines.append(f"{at(sec + 3 + k)} INFO {line}")
        self.voice.append({"id": cid, "t": at(sec, None), "whisper": whisper or heard,
                           "scribe": scribe or heard, "parakeet": heard, "heard": heard,
                           "dropped": None})
        return cid

    def write(self, folder: Path):
        (folder / "voice_log").mkdir(parents=True, exist_ok=True)
        with open(folder / "command_log.jsonl", "w", encoding="utf-8") as f:
            for r in self.rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        with open(folder / "jarvis.log", "w", encoding="utf-8") as f:
            f.write("\n".join(self.lines) + "\n")
        with open(folder / "voice_log" / "index.jsonl", "w", encoding="utf-8") as f:
            for v in self.voice:
                f.write(json.dumps(v, ensure_ascii=False) + "\n")


PAUSE = {"action": "pause", "app": "youtube"}
NETFLIX = {"action": "play", "app": "netflix"}


def standard() -> Builder:
    b = Builder()
    # "Pause the video." x3, every signal, with a check line; 60 s apart.
    for k in range(3):
        b.command(k * 60, "Pause the video.", "media", PAUSE,
                  local={"tool": "media", "args": {"action": "pause"}},
                  ok=["check: ok YouTube paused"])
    # "Play Netflix." x3, the eyes' check.
    for k in range(3):
        b.command(300 + k * 60, "Play Netflix.", "media", NETFLIX, context=NF_PAUSED,
                  ok=["eyes: Netflix -> ok=True said=DONE"])
    # A mishearing he corrected (23:20 on 2026-11-17).
    b.command(600, "Open things school on YouTube.", "youtube_open", {"query": "school"},
              local={"tool": "youtube_play", "args": {"query": "things school"}})
    b.command(613, 'Change the search to "Think School" on this tab.', "youtube_play",
              {"query": "Think School"})
    # Spotify's own result names what he said (20:08).
    b.lines.append(f"{at(700)} WARNING spotify: no playable result for 'see them' "
                   f"(last seen 'Seedhe Maut Artist')")
    # An unsure wake and a screen task: never learnt.
    b.command(800, "Pause the video.", "media", PAUSE, wake=UNSURE, ok=["check: ok"])
    b.command(900, "Turn on subtitles in Netflix.", "screen_task", {"goal": "subtitles"},
              ok=["check: ok"])
    return b


class LaneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_learnlocal_"))
        standard().write(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def lane(self, **cfg):
        lane = learnlocal.LocalLane(self.tmp, cfg, clock=lambda: ts(5000))
        lane.refresh()
        return lane

    def test_store_and_routing_files(self):
        lane = self.lane()
        store = [json.loads(x) for x in
                 (self.tmp / "confirmed.jsonl").read_text(encoding="utf-8").splitlines()]
        labels = [r["label"] for r in store]
        self.assertGreaterEqual(labels.count("confirmed"), 6)
        self.assertIn("wrong", labels)
        first = next(r for r in store if r["label"] == "confirmed")
        for k in ("heard", "hearings", "audio", "context", "tool", "args", "local", "claude",
                  "evidence", "category"):
            self.assertIn(k, first)
        self.assertEqual(first["context"], "front youtube; playing youtube")
        self.assertTrue(first["audio"].endswith(".wav"))
        routing = json.loads((self.tmp / "local_routing.json").read_text(encoding="utf-8"))
        self.assertEqual(routing["routing"], {"local_first": [], "skip_cloud_wait": []})
        self.assertIn("media.pause", routing["brain_agreement"])
        self.assertEqual(lane.route["local_first"], [])          # 3 commands is too few

    def test_nothing_learnt_from_unsure_wakes_or_screen_tasks(self):
        lane = self.lane()
        unsure = [i for i in lane.items if i.unsure]
        self.assertTrue(unsure)
        self.assertTrue(all(i.label != "confirmed" for i in unsure))
        memo = learnlocal.memorize(lane.items, 1)
        self.assertNotIn("turnonsubtitlesinnetflix", memo)

    def test_memorized_needs_the_owners_ok(self):
        lane = self.lane()                                       # memorized off (default)
        self.assertIsNone(lane.lookup("Pause the video.", "Pause the video.", YT_PLAYING))
        lane = self.lane(memorized=True)
        self.assertEqual(lane.lookup("Pause the video.", "Pause the video.", YT_PLAYING),
                         ("media", PAUSE))

    def test_memorized_respects_the_situation_and_the_hearings(self):
        lane = self.lane(memorized=True)
        nothing_plays = "Right now: Paused: Spotify (A - B). In front: Claude, Claude."
        self.assertIsNone(lane.lookup("Pause the video.", None, nothing_plays))
        self.assertIsNone(lane.lookup("Pause the video.", "Paulus video.", YT_PLAYING))
        self.assertIsNone(lane.lookup("Pause the video.", None, YT_PLAYING, unsure=True))
        self.assertIsNone(lane.lookup("Pause the video.", None, YT_PLAYING, answering=True))
        # "Play Netflix" names its app: any situation.
        self.assertEqual(lane.lookup("Hey Jarvis, play Netflix", None, YT_PLAYING),
                         ("media", NETFLIX))

    def test_a_contradiction_blocks_memorizing(self):
        b = standard()
        b.command(1200, "Pause the video.", "media", PAUSE, ok=["check: ok"])
        b.command(1206, "Play the video.", "media", {"action": "play", "app": "youtube"})
        b.write(self.tmp)
        lane = self.lane(memorized=True)
        self.assertIsNone(lane.lookup("Pause the video.", None, YT_PLAYING))
        lane = self.lane(memorized=True, memorize_max_wrong=0.5)
        self.assertEqual(lane.lookup("Pause the video.", None, YT_PLAYING), ("media", PAUSE))

    def test_local_first_after_enough_agreement(self):
        lane = self.lane(local_first=True, min_commands=3, min_agreement=0.97)
        self.assertIn("media.pause", lane.route["local_first"])
        self.assertTrue(lane.accept_local(("media", {"action": "pause"}), "pause the video"))
        self.assertFalse(lane.accept_local(("media", {"action": "pause"}), "pause the video",
                                           unsure=True))
        self.assertFalse(lane.accept_local(("youtube_play", {"query": "x"}), "play x"))
        self.assertFalse(lane.accept_local(("screen_task", {"goal": "x"}), "do x"))
        off = self.lane(local_first=False, min_commands=3)
        self.assertFalse(off.accept_local(("media", {"action": "pause"}), "pause the video"))

    def test_a_disagreement_keeps_it_on_claude(self):
        b = standard()
        b.command(1300, "Pause the video.", "media", PAUSE,
                  local={"tool": "media", "args": {"action": "play"}})
        b.write(self.tmp)
        lane = self.lane(local_first=True, min_commands=3, min_agreement=0.97)
        self.assertNotIn("media.play", lane.route["local_first"])   # 0 of 1 agree
        self.assertIn("media.pause", lane.route["local_first"])

    def test_wrong_after_local_first_demotes(self):
        b = standard()
        b.rows[0]["brain"] = "local-first"
        b.command(5, "Play the video.", "media", {"action": "play", "app": "youtube"})
        b.write(self.tmp)
        lane = self.lane(local_first=True, min_commands=2)
        self.assertNotIn("media.pause", lane.route["local_first"])

    def test_skip_cloud_wait_by_hearing_agreement(self):
        lane = self.lane(hearing_min_commands=3, hearing_min_agreement=0.9)
        self.assertIn("media.pause", lane.route["skip_cloud_wait"])
        self.assertTrue(lane.skip_cloud_wait(("media", {"action": "pause"})))
        self.assertFalse(lane.skip_cloud_wait(("youtube_play", {"query": "x"})))

    def test_progress_text(self):
        lane = self.lane()
        text = lane.progress_text()
        self.assertIn("without Claude", text)
        self.assertIn("Confirmed commands:", text)
        self.assertIn("Whisper heard the same words as Scribe", text)
        self.assertNotIn("—", text)

    def test_name_fixes(self):
        lane = self.lane()
        names = {f["name"]: f for f in lane.fixes}
        self.assertIn("Think School", names)
        self.assertIn("things school", names["Think School"]["heard"])
        self.assertIn("Seedhe Maut", names)
        self.assertEqual(names["Seedhe Maut"]["kind"], "Spotify artist")


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_export_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_whisper_manifest_only_with_agreeing_hearings(self):
        b = standard()
        b.command(1500, "Play Netflix.", "media", NETFLIX, context=NF_PAUSED,
                  ok=["eyes: Netflix -> ok=True"], scribe="Play Netflix.",
                  whisper="Layer Netflix.", heard_2="Player Netflix")
        b.write(self.tmp)
        lane = learnlocal.LocalLane(self.tmp, clock=lambda: ts(5000))
        lane.refresh(write=False)
        rows = learnlocal.export_whisper(lane.items, self.tmp)
        self.assertGreaterEqual(len(rows), 6)
        for r in rows:
            self.assertEqual(set(r), {"id", "audio", "text", "source", "split"})
            self.assertEqual(r["source"], "voice_log")
            self.assertIn(r["split"], ("train", "test"))
            self.assertTrue(r["audio"].startswith(str(self.tmp)))
        texts = {r["text"] for r in rows}
        self.assertIn("Pause the video.", texts)
        # Only Scribe and Parakeet heard "Play Netflix." for the last one: still two.
        self.assertFalse(any("Layer" in t for t in texts))
        self.assertFalse(list(self.tmp.glob("*.jsonl.tmp")))

    def test_split_is_stable(self):
        self.assertEqual(learnlocal._split("20261117-210000-001"),
                         learnlocal._split("20261117-210000-001"))

    def test_qwen_examples(self):
        b = standard()
        b.write(self.tmp)
        lane = learnlocal.LocalLane(self.tmp, clock=lambda: ts(5000))
        lane.refresh(write=False)
        rows = learnlocal.export_qwen(lane.items, system="SYSTEM")
        self.assertTrue(rows)
        msgs = rows[0]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant"])
        self.assertIn("Request: Pause the video.", msgs[1]["content"])
        self.assertIn("Right now: Playing: YouTube", msgs[1]["content"])
        self.assertEqual(json.loads(msgs[2]["content"]), {"tool": "media", "args": PAUSE})
        self.assertFalse(any(r["category"] in ("steps", "answer", "ask") for r in rows))

    def test_phrase_recorder_import(self):
        folder = self.tmp / "phrase_train"
        folder.mkdir()
        (folder / "index.jsonl").write_text(
            json.dumps({"id": "p1", "audio": "p1.wav", "text": " Play  Kesariya "}) + "\n"
            + json.dumps({"id": "p2", "wav": "C:/x/p2.wav", "phrase": "Pause the video",
                          "split": "test"}) + "\n" + "not json\n" + json.dumps({"id": "p3"})
            + "\n", encoding="utf-8")
        rows = learnlocal.import_phrases(folder)
        self.assertEqual([r["id"] for r in rows], ["p1", "p2"])
        self.assertEqual(rows[0]["text"], "Play Kesariya")
        self.assertEqual(rows[0]["source"], "phrase_train")
        self.assertTrue(rows[0]["audio"].endswith("p1.wav"))
        self.assertEqual(rows[1]["split"], "test")
        self.assertEqual(learnlocal.import_phrases(self.tmp / "missing"), [])


class ReplayTest(unittest.TestCase):
    """The local model answers in a batch now (design note), not live."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_replay_"))
        b = Builder()
        for k in range(4):                  # no live local answers in this log
            b.command(k * 60, "Pause the video.", "media", PAUSE, local=False,
                      ok=["check: ok"])
        b.command(400, "Play Netflix.", "media", NETFLIX, local=False, context=NF_PAUSED,
                  ok=["eyes: Netflix -> ok=True"])
        b.write(self.tmp)
        self.lane = learnlocal.LocalLane(self.tmp, {"min_commands": 3, "local_first": True,
                                                    "replay_min_new": 3},
                                         clock=lambda: ts(5000))
        self.lane.refresh(write=False)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_replay_records_and_one_failure(self):
        def decide(item):
            if "Netflix" in item.heard:
                raise TimeoutError("slow")
            return "media", {"action": "pause"}
        clock = iter(range(100)).__next__
        recs = learnlocal.replay(self.lane.items, decide, "m.gguf", clock=clock)
        self.assertEqual(len(recs), 5)
        self.assertEqual(sum(1 for r in recs if "local" in r), 4)
        bad = [r for r in recs if "error" in r]
        self.assertEqual(len(bad), 1)
        self.assertIn("TimeoutError", bad[0]["error"])
        again = learnlocal.replay(self.lane.items, decide, "m.gguf",
                                  done={r["id"] for r in recs})
        self.assertEqual(again, [])
        self.assertEqual(len(learnlocal.replay(self.lane.items, decide, "m.gguf", limit=2)), 2)
        stopped = learnlocal.replay(self.lane.items, decide, "m.gguf", should_stop=lambda: True)
        self.assertEqual(stopped, [])

    def test_replayed_answers_feed_the_counts(self):
        self.assertTrue(self.lane.replay_due())
        self.assertEqual(self.lane.bstats, {})           # no local answers yet
        recs = learnlocal.replay(self.lane.items, lambda i: ("media", {"action": "pause"})
                                 if "Pause" in i.heard else ("media", NETFLIX), "m.gguf")
        recs.append({"id": recs[0]["id"], "model": "other.gguf",
                     "local": {"tool": "ignore", "args": {}}})
        with open(self.tmp / learnlocal.REPLAY_FILE, "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
        lane = learnlocal.LocalLane(self.tmp, {"min_commands": 3, "local_first": True,
                                               "model": "m.gguf", "replay_min_new": 3},
                                    clock=lambda: ts(5000))
        lane.refresh(write=False)
        self.assertEqual(lane.bstats["media.pause"]["n"], 4)
        self.assertEqual(lane.bstats["media.pause"]["agree"], 4)
        self.assertIn("media.pause", lane.route["local_first"])
        self.assertFalse(lane.replay_due())
        any_model = learnlocal.load_replays(self.tmp / learnlocal.REPLAY_FILE)
        self.assertEqual(any_model[recs[0]["id"]]["tool"], "ignore")   # the newest line


class SituationTest(unittest.TestCase):
    def test_situation(self):
        s = learnlocal.situation(
            "Right now: Playing: YouTube in Brave (A. B). Paused: Spotify (Don Toliver - You "
            "(feat. Travis Scott)); Netflix in Brave. In front: VLC (video player), x.")
        self.assertEqual(s["playing"], ["youtube"])
        self.assertEqual(s["paused"], ["netflix", "spotify"])
        self.assertEqual(s["front"], "video player")
        self.assertEqual(learnlocal.situation(None)["front"], "")

    def test_action_signature(self):
        self.assertEqual(learnlocal.action_signature("media", {"action": "pause"}, YT_PLAYING),
                         "playing=youtube")
        self.assertEqual(learnlocal.action_signature("app_control", {"action": "full_screen"},
                                                     YT_PLAYING), "front=youtube")

    def test_situated(self):
        self.assertFalse(learnlocal.situated("media", NETFLIX, "Play Netflix."))
        self.assertTrue(learnlocal.situated("media", PAUSE, "Pause the video."))
        self.assertTrue(learnlocal.situated("media", {"action": "pause"}, "Pause."))
        self.assertFalse(learnlocal.situated("spotify_play", {"query": "Kesariya"},
                                             "Play Kesariya"))
        self.assertTrue(learnlocal.situated("youtube_play", {"query": "SIDEMEN FIRST"},
                                            "Play the video I was watching"))


class Swap(unittest.TestCase):
    def test_a_file_that_is_being_read_is_tried_again(self):
        import os, tempfile
        from pathlib import Path
        from unittest import mock
        from jarvis import learnlocal
        real, calls = os.replace, []

        def busy(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            real(a, b)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(learnlocal.time, "sleep"), \
                mock.patch.object(learnlocal.os, "replace", busy):
            learnlocal._atomic_write(Path(d) / "x.jsonl", "new")
            self.assertEqual((Path(d) / "x.jsonl").read_text(encoding="utf-8"), "new")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(learnlocal.time, "sleep"), \
                mock.patch.object(learnlocal.os, "replace", side_effect=PermissionError):
            self.assertRaises(PermissionError, learnlocal._atomic_write, Path(d) / "x.jsonl", "new")


if __name__ == "__main__":
    unittest.main()
