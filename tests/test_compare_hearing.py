"""scripts/compare_hearing.py with fake sockets: no network, no key, no real clip."""
import contextlib
import importlib.util
import io
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

spec = importlib.util.spec_from_file_location(
    "compare_hearing", Path(__file__).resolve().parents[1] / "scripts" / "compare_hearing.py")
ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)


def clip(text="play lofi", cat="music", names=(), seconds=0.5, cid="c"):
    a = np.concatenate([np.full(int(seconds * 16000), 0.5, np.float32), np.zeros(ch.TAIL, np.float32)])
    return {"id": cid, "text": text, "cat": cat, "names": list(names), "audio": a,
            "speech_end": seconds, "seconds": len(a) / 16000}


class Socket:
    """Answers like the documented protocols."""

    def __init__(self, url, headers, timeout, fail=None):
        self.url, self.headers, self.sent, self.q, self.fail = url, headers, [], queue.Queue(), fail
        self.openai = "openai" in url
        self.put({"type": "session.created"} if self.openai else {"message_type": "session_started"})

    def put(self, m):
        self.q.put(json.dumps(m))

    def send(self, raw):
        m = json.loads(raw)
        self.sent.append(m)
        item = "conversation.item.input_audio_transcription."
        if self.fail and m.get("type") != "session.update":
            return self.put(self.fail)
        if m.get("type") == "session.update":
            self.put({"type": "session.updated"})
        elif m.get("type") == "input_audio_buffer.commit":
            self.put({"type": item + "delta", "item_id": "1", "delta": "play lofi"})
            self.put({"type": item + "completed", "item_id": "1", "transcript": "Play lofi."})
        elif m.get("commit"):
            self.put({"message_type": "partial_transcript", "text": "play"})
            self.put({"message_type": "committed_transcript", "text": "Play lofi."})

    def __iter__(self):
        while (m := self.q.get()) is not None:
            yield m

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.q.put(None)


class Arms(unittest.TestCase):
    def go(self, arm, **k):
        made = []

        def connect(*a):
            made.append(Socket(*a, **k))
            return made[0]
        try:
            return ch.hear(arm, clip(), ["Spotify"], "KEY", connect=connect, timeout=3), made[0]
        except ch.Failed as e:
            return e, made[0]

    def test_the_two_elevenlabs_arms_differ_only_in_the_setting(self):
        (r, a), (_, b) = self.go("eleven"), self.go("eleven_multi")
        self.assertEqual(r["text"], "Play lofi.")
        self.assertNotIn("multilang", a.url)
        self.assertEqual(b.url.replace("&multilang_mode=true", ""), a.url)
        self.assertEqual(a.sent, b.sent)
        self.assertNotIn("KEY", a.url)

    def test_openai_session_and_24_khz_audio(self):
        r, s = self.go("openai")
        self.assertEqual(r["text"], "Play lofi.")
        i = s.sent[0]["session"]["audio"]["input"]
        self.assertEqual((i["format"]["rate"], i["turn_detection"], i["transcription"]["keywords"]),
                         (24000, None, ["Spotify"]))
        import base64
        n = sum(len(base64.b64decode(m["audio"])) for m in s.sent if "audio" in m)
        self.assertEqual(n, int(0.75 * 24000) * 2)

    def test_times_are_real_and_ordered(self):
        r, _ = self.go("openai")
        self.assertGreaterEqual(r["commit_ms"], 0)
        self.assertGreaterEqual(r["voice_ms"], 240)          # the 0.25 s tail counts
        self.assertLessEqual(r["stable_ms"], r["voice_ms"])

    def test_a_server_error_is_a_failure_not_an_empty_answer(self):
        e, _ = self.go("openai", fail={"type": "error", "error": {"code": "insufficient_quota", "message": "x"}})
        self.assertIsInstance(e, ch.Failed)
        self.assertIn("insufficient_quota", str(e))


class Money(unittest.TestCase):
    KEYS = {"eleven": "E1", "eleven_multi": "E1", "openai": "O1"}

    def test_the_plan_and_the_run_stay_under_the_limit(self):
        many = [clip(seconds=5, cid=str(i)) for i in range(200)]
        chosen = ch.choose(many, ch.ARMS, 0.10)
        self.assertTrue(10 < len(chosen) < 200)
        self.assertLessEqual(sum(ch.usd(a, c["seconds"]) for c in chosen for a in ch.ARMS), 0.10)

        def hearer(a, c, t, k, on_audio):
            on_audio()
            return {"text": "play lofi", "commit_ms": 1, "voice_ms": 1, "stable_ms": 1}
        r = ch.run(many, ch.ARMS, self.KEYS, [], 0.05, hearer, say=lambda s: None)
        self.assertLessEqual(r["usd"], 0.05)
        self.assertEqual(r["stopped"], "money limit")

    def test_a_broken_service_stops_after_three_and_keys_never_show(self):
        calls = []

        def hearer(a, c, t, k, on_audio):
            calls.append(a)
            if a == "openai":
                raise ch.Failed(f"bad key {k}")
            on_audio()
            return {"text": "play lofi", "commit_ms": 1, "voice_ms": 1, "stable_ms": 1}
        r = ch.run([clip(cid=str(i)) for i in range(6)], ch.ARMS, self.KEYS, [], 1, hearer, say=lambda s: None)
        self.assertEqual(calls.count("openai"), 3)
        self.assertNotIn("O1", json.dumps(r))
        self.assertEqual(len(calls), 3 * 3 + 3 * 2)

    def test_without_run_nothing_is_sent(self):
        with mock.patch.object(ch, "find_clips", return_value=[]), mock.patch.object(ch, "run") as run, \
                mock.patch.object(ch, "find_key", return_value="SECRET"), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            ch.main([])
            ch.main(["--run"])
        run.assert_not_called()
        self.assertNotIn("SECRET", out.getvalue())


class Clips(unittest.TestCase):
    def test_only_scripted_lines_and_never_chat_lines_or_the_voice_log(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "phrase_train" / "b").mkdir(parents=True)
            (d / "voice_log" / "20261201").mkdir(parents=True)
            (d / "voice_log" / "20261201" / "x.wav").write_bytes(b"")
            rows = [("1", "music", "ok"), ("2", "whatsapp", "ok"), ("3", "music", "low: quiet")]
            for n, _, _ in rows:
                (d / "phrase_train" / "b" / f"{n}.wav").write_bytes(b"")
            (d / "phrase_train" / "index.jsonl").write_text("\n".join(json.dumps(
                {"id": n, "cat": c, "quality": q, "text": "t", "names": [["Kesariya", "song"]],
                 "audio": f"b/{n}.wav"}) for n, c, q in rows))
            got = ch.find_clips(d)
        self.assertEqual([c["path"].name for c in got], ["1.wav"])
        self.assertIn("Kesariya", ch.word_list(got))

    def test_hindi_letters_and_roman_letters_score_the_same(self):
        self.assertEqual(ch.score(clip("play kesariya"), "play केसरिया")["wrong"], 0)

    def test_summary_compares_only_clips_every_service_answered(self):
        ok = {"text": "a", "wrong": 0, "words": 2, "exact": True, "names": 0, "names_missed": 0,
              "commit_ms": 1, "voice_ms": 1, "stable_ms": 1}
        rows = [{"cat": "music", "arms": dict.fromkeys(ch.ARMS, ok)},
                {"cat": "music", "arms": {"eleven": ok, "eleven_multi": ok, "openai": {"error": "x"}}}]
        out = "\n".join(ch.summary(rows, ch.ARMS))
        self.assertIn("1 of 2", out)
        self.assertIn("1 failed", out)


if __name__ == "__main__":
    unittest.main()
