"""ElevenLabs Scribe v3 as the main hearing (design note: "make the switch to
ElevenLabs Scribe V3"). Fake HTTP and a fake Whisper only: nothing here touches the
network, the GPU, the mic, the registry key or data/voice_log."""
import json
import logging
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import requests

from jarvis import listener, scribe, voicelog


# No test here may open a real ElevenLabs socket (review 2026-11-18): the real connector is
# replaced for the whole module, and its use fails the module.
_NO_SOCKET = mock.patch.object(scribe, "ws_connect",
                               side_effect=AssertionError("a test tried a real socket"))


def setUpModule():
    _NO_SOCKET.start()


def tearDownModule():
    used = _NO_SOCKET.target.ws_connect.called
    _NO_SOCKET.stop()
    if used:
        raise AssertionError("a test called the real scribe.ws_connect")

# Made up; must never reach a log. Built at run time so secret scanners never flag this file.
KEY = "sk_" + "test_" + "9f8e7d6c5b4a39281706f5e4d3c2b1a0"
# The batch path (one POST after he stops); realtime: tests/test_scribe_live.py.
CFG = {"cloud": "elevenlabs", "cloud_mode": "batch", "cloud_model": "scribe_v3",
       "cloud_language": "en",
       "cloud_wait": 0.05, "cloud_timeout": 5.0, "cloud_keepalive": 0,
       "cloud_app_terms": list(scribe.APP_TERMS), "cloud_max_keyterms": 50}


def tone(seconds=1.0, amp=0.3):
    t = np.arange(int(16000 * seconds)) / 16000
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


class Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text, self.content = status, body, text, b""

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    """Records every request. answer(n) -> Resp or raises; block: an Event the post waits
    on first (a slow Scribe)."""

    def __init__(self, answer=None, block: threading.Event | None = None):
        self.posts, self.gets = [], []
        self.answer = answer or (lambda n: Resp(body={"text": "Open Think School on YouTube."}))
        self.block = block

    def post(self, url, headers=None, data=None, files=None, timeout=None):
        self.posts.append({"url": url, "headers": dict(headers or {}), "data": list(data or []),
                           "files": files, "timeout": timeout})
        if self.block is not None:
            self.block.wait(10)
        return self.answer(len(self.posts))

    def get(self, url, **kw):
        self.gets.append(url)
        return Resp()

    def close(self):
        pass


class FakeWhisper:
    ready = True

    def __init__(self, en="Open things school on YouTube.", hi=""):
        self.cfg = {"hindi": True, "timeout": 3.0}
        self.en, self.hi = en, hi

    def transcribe(self, audio, timeout=None, language=None):
        return self.hi if language == "hi" else self.en


class LogCatcher(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        line = record.getMessage()
        if record.exc_info:
            line += logging.Formatter().formatException(record.exc_info)
        self.lines.append(line)

    def text(self):
        return "\n".join(self.lines)


class Base(unittest.TestCase):
    def setUp(self):
        self.logs = LogCatcher()
        lg = logging.getLogger("jarvis")
        self._level = lg.level
        lg.setLevel(logging.DEBUG)
        lg.addHandler(self.logs)
        self.addCleanup(lambda: (lg.removeHandler(self.logs), lg.setLevel(self._level)))
        # Never the real key from the registry or environment.
        p = mock.patch.object(scribe, "find_key", return_value="")
        p.start()
        self.addCleanup(p.stop)

    def make_scribe(self, session, **cfg):
        return scribe.Scribe(dict(CFG, **cfg), key=KEY, session=session)


class ListenerBase(Base):
    def make_listener(self, parakeet="Open think cool on YouTube."):
        lis = listener.Listener.__new__(listener.Listener)
        lis.overlay = mock.Mock()
        stream = SimpleNamespace(accept_waveform=lambda r, a: None,
                                 result=SimpleNamespace(text=parakeet))
        lis.final = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda s: None)
        lis.voice = SimpleNamespace(score_cmd=lambda a: 0.5, accept=lambda *a: (True, 1.0),
                                    probably_owner=lambda v: False)
        lis._wake_voice, lis._wake_s, lis._pause_only, lis._follow = 0.7, 1.0, False, False
        lis._wake_meta = {"stock": 0.4, "personal": 0.99, "voice": 0.7, "echo": "voice",
                          "strong": True, "unsure": False}
        lis._wake_clip = tone(2.0)
        lis._running, lis._ring = False, deque()
        lis._reset_wake = lambda: None
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vdir = Path(tmp.name)
        lis.voicelog = voicelog.VoiceLog(self.vdir, sync=True)
        return lis

    def make_app(self, sc, whisper=None, names=(), dry_run=False):
        self.handled = []
        return SimpleNamespace(
            whisper=whisper if whisper is not None else FakeWhisper(), scribe=sc,
            memory=SimpleNamespace(known_names=lambda: list(names)), dry_run=dry_run,
            follow_up=None, handle=lambda text, meta: self.handled.append((text, meta)),
            wake_ended=lambda said_nothing: None)

    def rows(self):
        f = self.vdir / "index.jsonl"
        return [json.loads(l) for l in f.read_text("utf-8").splitlines()] if f.exists() else []


# ------------------------------------------------------------------ the decision
class WhichHearingWins(ListenerBase):
    def test_scribe_wins_when_on_time_and_whisper_is_the_second_hearing(self):
        session = FakeSession()
        sc = self.make_scribe(session)
        lis = self.make_listener()
        app = self.make_app(sc)
        lis._finish(tone(), "open things", app, "Open think school.")
        self.assertEqual(len(session.posts), 1)
        text, meta = self.handled[0]
        self.assertEqual(text, "Open Think School on YouTube.")
        self.assertEqual(meta["alt"], "Open things school on YouTube.")    # Whisper
        row = self.rows()[0]
        self.assertEqual(row["scribe"], "Open Think School on YouTube.")
        self.assertEqual(row["hearing"], "scribe")
        self.assertFalse(row["scribe_late"])
        self.assertIsInstance(row["scribe_ms"], int)
        self.assertIsInstance(row["whisper_ms"], int)
        self.assertEqual(row["whisper"], "Open things school on YouTube.")
        self.assertIn("hearing: scribe;", self.logs.text())
        self.assertIn("today 1 s", self.logs.text())

    def test_whisper_wins_when_scribe_is_slow(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        session = FakeSession(block=gate)
        sc = self.make_scribe(session)
        lis = self.make_listener()
        lis._finish(tone(), "open things", self.make_app(sc), "Open think school.")
        text, meta = self.handled[0]
        self.assertEqual(text, "Open things school on YouTube.")
        self.assertEqual(meta["alt"], "Open think school.")                # no backup: Whisper has it
        row = self.rows()[0]
        self.assertTrue(row["scribe_late"])
        self.assertEqual(row["hearing"], "whisper")
        self.assertIn("hearing: whisper (scribe over 0.05 s after the local hearing)",
                      self.logs.text())
        self.assertEqual(sc._strikes, 1)

    def test_whisper_wins_when_scribe_errors(self):
        for answer in (lambda n: Resp(500, {"detail": "server error"}),
                       lambda n: (_ for _ in ()).throw(requests.Timeout()),
                       lambda n: Resp(200, None, "not json")):
            with self.subTest(answer=answer):
                sc = self.make_scribe(FakeSession(answer))
                lis = self.make_listener()
                lis._finish(tone(), "open things", self.make_app(sc), "Open think school.")
                self.assertEqual(self.handled[0][0], "Open things school on YouTube.")
                self.assertEqual(self.rows()[0]["hearing"], "whisper")
                self.assertTrue(self.rows()[0]["scribe_error"])
        self.assertIn("scribe failed: HTTP 500: server error", self.logs.text())

    def test_whisper_alone_without_a_key_or_without_scribe(self):
        no_key = scribe.Scribe(dict(CFG), key="", session=FakeSession())
        self.assertFalse(no_key.available())
        for sc in (no_key, None):
            lis = self.make_listener()
            lis._finish(tone(), "open things", self.make_app(sc), "Open think school.")
            self.assertEqual(self.handled[0][0], "Open things school on YouTube.")
            row = self.rows()[0]
            self.assertIsNone(row["scribe"])
            self.assertEqual(row["hearing"], "whisper")
        self.assertEqual(no_key.session.posts, [])
        self.assertNotIn("hearing: scribe", self.logs.text())

    def test_without_whisper_scribe_wins_and_no_backup_is_asked(self):
        sc = self.make_scribe(FakeSession())
        lis = self.make_listener()
        app = self.make_app(sc, whisper=SimpleNamespace(ready=False, cfg={}))
        lis._finish(tone(), "open things", app, "Open think school.")
        text, meta = self.handled[0]
        self.assertEqual(text, "Open Think School on YouTube.")
        self.assertEqual(meta["alt"], "Open think school.")

    def test_hindi_letters_from_scribe_go_where_the_hindi_pass_goes(self):
        said = "सीधे मौत का गाना play करो"
        sc = self.make_scribe(FakeSession(lambda n: Resp(body={"text": said})))
        lis = self.make_listener()
        app = self.make_app(sc, whisper=FakeWhisper("Play Sidhe Maut song.", "सीधे मौत"))
        lis._finish(tone(), "play", app, "Play see the mouth.")
        text, meta = self.handled[0]
        self.assertEqual(text, "Play Sidhe Maut song.")
        self.assertEqual(meta["hindi"], said)
        self.assertEqual(self.rows()[0]["hearing"], "whisper")

    def test_a_listed_name_no_other_hearing_has_is_only_the_second_hearing(self):
        # 2026-11-18 test: with a names list Scribe wrote "Kesariya" for "Play some".
        sc = self.make_scribe(FakeSession(lambda n: Resp(
            body={"text": "Kesariya lofi music on Spotify."})))
        lis = self.make_listener(parakeet="play some lofi music on spotify")
        app = self.make_app(sc, whisper=FakeWhisper("Play some lo-fi music on Spotify."),
                            names=["Kesariya"])
        lis._finish(tone(), "play some", app, "Play some lofi music on Spotify")
        text, meta = self.handled[0]
        self.assertEqual(text, "Play some lo-fi music on Spotify.")
        self.assertEqual(meta["alt"], "Kesariya lofi music on Spotify.")
        self.assertIn("scribe's 'Kesariya' is in no other hearing", self.logs.text())

    def test_a_name_the_other_hearings_half_caught_stays_with_scribe(self):
        sc = self.make_scribe(FakeSession(lambda n: Resp(
            body={"text": "Play the Angry Ginge video."})))
        lis = self.make_listener(parakeet="play the andre ginge video")
        app = self.make_app(sc, whisper=FakeWhisper("Play the agri change video."),
                            names=["Angry Ginge"])
        lis._finish(tone(), "play the", app, "Play the angry jinx video")
        self.assertEqual(self.handled[0][0], "Play the Angry Ginge video.")

    def test_the_name_that_is_on_this_pc(self):
        """28 Dec 2026: no hearing had the app's name, together they did. The other hearing stays the second one."""
        from jarvis import quicklane, vocab
        for on, want in ((True, "Open Inkscape"), (False, "Open ink skip.")):
            with self.subTest(on=on), mock.patch.object(vocab, "_enabled", on), \
                    mock.patch.object(quicklane, "_NAMES", lambda: ["Inkscape", "Notepad"]):
                sc = self.make_scribe(FakeSession(lambda n: Resp(body={"text": "Open ink skip."})))
                app = self.make_app(sc, whisper=FakeWhisper("Open in cape."))
                self.make_listener(parakeet="open inks cave")._finish(tone(), "open", app, "open inks cave")
                self.assertEqual((self.handled[0][0], self.handled[0][1]["alt"]), (want, "Open in cape."))

    def test_made_up_or_empty_scribe_text_is_not_used(self):
        for said in ("", "Thank you.", "(music)"):
            with self.subTest(said=said):
                c = scribe.choose(said, ("open youtube", "open you tube"),
                                  {"whisper": "open youtube", "parakeet": "open you tube",
                                   "streaming": "", "hindi": ""})
                self.assertEqual((c.text, c.alt, c.won), ("open youtube", "open you tube",
                                                          "whisper"))


# ------------------------------------------------------------------ what is sent
class HindiAfterAnOrder(unittest.TestCase):
    """28 Dec 2026: an English order and then Hindi talk: Whisper's guess at all of it was the main hearing."""

    def pick(self, whisper, parakeet, cloud):
        return scribe.choose(cloud, (whisper, parakeet), {"whisper": whisper, "parakeet": parakeet}).text

    def test_the_hearing_that_has_the_order(self):
        order = "Make second monitor my primary monitor."
        self.assertEqual(self.pick("I am a second monitor, my friend.", order, order + " \u092d\u093e\u0908"), order)

    def test_a_part_of_it_does_not_win(self):
        whole = "Where is it? Move my notes to monitor two."
        self.assertEqual(self.pick(whole, "Move my notes to monitor two.",
                                   "\u0915\u0939\u093e\u0901? Move my notes to monitor two."), whole)


class WhatIsSent(ListenerBase):
    def test_request_format_and_keyterms_from_memory_names(self):
        session = FakeSession()
        sc = self.make_scribe(session)
        lis = self.make_listener()
        app = self.make_app(sc, names=["Think School", "Angry Ginge", "think school",
                                       "x" * 60, "a b c d e f", "Don Toliver"])
        audio = tone(1.0)
        lis._finish(audio, "open things", app, "Open think school.")
        post = session.posts[0]
        self.assertEqual(post["url"], "https://api.elevenlabs.io/v1/speech-to-text")
        self.assertEqual(post["headers"], {"xi-api-key": KEY})
        fields = post["data"]
        for f in (("model_id", "scribe_v3"), ("language_code", "en"),
                  ("file_format", "pcm_s16le_16"), ("tag_audio_events", "false")):
            self.assertIn(f, fields)
        terms = [v for k, v in fields if k == "keyterms"]
        # App names, then his names newest first; repeats, over-long and 6-word names out.
        self.assertEqual(terms, scribe.APP_TERMS + ["Don Toliver", "think school",
                                                    "Angry Ginge"])
        name, body, ctype = post["files"]["file"]
        self.assertEqual(len(body), 2 * len(audio))
        self.assertEqual(ctype, "application/octet-stream")

    def test_keyterms_only_from_memory_and_app_names(self):
        sc = self.make_scribe(FakeSession(), cloud_max_keyterms=12)
        mem = SimpleNamespace(known_names=lambda: [f"Name {i}" for i in range(40)])
        terms = sc.keyterms(mem)
        self.assertEqual(len(terms), 12)
        self.assertEqual(terms[-2:], ["Name 39", "Name 38"])
        self.assertEqual(sc.keyterms(None), scribe.APP_TERMS)
        self.assertEqual(scribe.keyterms(mem, dict(CFG, cloud_keyterms=False)), [])
        self.assertEqual(sc.names_only(terms), ["Name 39", "Name 38"])

    def test_no_cloud_call_in_a_dry_run(self):
        session = FakeSession()
        lis = self.make_listener()
        lis._finish(tone(), "open things", self.make_app(self.make_scribe(session),
                                                         dry_run=True), "Open think school.")
        self.assertEqual(session.posts, [])
        self.assertEqual(self.handled[0][0], "Open things school on YouTube.")

    def test_no_cloud_call_while_another_app_records_from_the_mic(self):
        session = FakeSession()
        lis = self.make_listener()
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: "Wispr Flow")
        lis._finish(tone(), "open things", self.make_app(self.make_scribe(session)),
                    "Open think school.")
        self.assertEqual(session.posts, [])
        self.assertIn("cloud hearing skipped: Wispr Flow is recording", self.logs.text())

    def test_a_too_quiet_command_sends_nothing(self):
        session = FakeSession()
        lis = self.make_listener()
        lis._finish(tone(amp=0.001), "", self.make_app(self.make_scribe(session)))
        self.assertEqual(session.posts, [])

    def test_seconds_sent_are_counted_per_day(self):
        day = ["2026-11-18"]
        sc = scribe.Scribe(dict(CFG), key=KEY, session=FakeSession(), today=lambda: day[0])
        sc.transcribe(tone(1.0))
        sc.transcribe(tone(2.0))
        self.assertAlmostEqual(sc.sent_today(), 3.0)
        day[0] = "2026-11-19"
        self.assertEqual(sc.sent_today(), 0.0)
        sc.transcribe(tone(0.5))
        self.assertAlmostEqual(sc.sent_today(), 0.5)


# ------------------------------------------------------------------ failures
class Failures(Base):
    def test_rests_after_three_late_or_failed_answers_then_tries_again(self):
        now = [100.0]
        sc = scribe.Scribe(dict(CFG, cloud_rest=120), key=KEY, session=FakeSession(),
                           clock=lambda: now[0])
        for _ in range(2):
            sc.outcome(False)
        self.assertTrue(sc.available())
        sc.outcome(False)
        self.assertFalse(sc.available())
        now[0] += 121
        self.assertTrue(sc.available())
        sc.outcome(False)                       # still failing: rests again at once
        self.assertFalse(sc.available())
        now[0] += 121
        sc.outcome(True)
        self.assertTrue(sc.available())
        self.assertEqual(sc._strikes, 0)
        self.assertIn("Whisper alone for 120 s", self.logs.text())
        self.assertIn("answering in time again", self.logs.text())

    def test_no_connection_rests_only_ten_seconds(self):
        now = [100.0]
        refused = OSError(10013, "blocked", None, 10013)
        for error, rest in ((lambda sc: sc.handshake_error(refused), 10), (lambda sc: scribe.ScribeError("late"), 120),
                            (lambda sc: sc.handshake_error(mock.Mock(response=mock.Mock(status_code=401, body=b"{}"))), 120)):
            sc = scribe.Scribe(dict(CFG, cloud_rest=120), key=KEY, session=FakeSession(), clock=lambda: now[0])
            for _ in range(scribe.STRIKES):
                sc.outcome(False, error(sc))
            now[0] += rest - 1
            self.assertFalse(sc.available())
            now[0] += 2
            self.assertTrue(sc.available())

    def test_refused_keyterms_are_dropped_from_then_on(self):
        def answer(n):
            return Resp(400, {"detail": {"message": "invalid keyterms"}}) if n == 1 \
                else Resp(body={"text": "ok then"})
        session = FakeSession(answer)
        sc = self.make_scribe(session)
        with self.assertRaises(scribe.ScribeError):
            sc.transcribe(tone(), ["Think School"])
        self.assertEqual(sc.transcribe(tone(), ["Think School"]), "ok then")
        self.assertIn(("keyterms", "Think School"), session.posts[0]["data"])
        self.assertNotIn(("keyterms", "Think School"), session.posts[1]["data"])

    def test_a_dropped_kept_alive_connection_is_retried_once(self):
        def answer(n):
            if n == 1:
                raise requests.ConnectionError("Connection aborted.")
            return Resp(body={"text": "open youtube"})
        session = FakeSession(answer)
        self.assertEqual(self.make_scribe(session).transcribe(tone()), "open youtube")
        self.assertEqual(len(session.posts), 2)
        always = FakeSession(lambda n: (_ for _ in ()).throw(requests.ConnectionError("x")))
        with self.assertRaises(scribe.ScribeError):
            self.make_scribe(always).transcribe(tone())
        self.assertEqual(len(always.posts), 2)

    def test_a_refused_request_keeps_the_windows_code_and_host(self):
        def refuse(n):
            err = OSError(13, "forbidden", None, 10013)
            err.winerror = 10013                # Linux drops the 4th argument
            try:
                raise err
            except OSError as e:
                raise requests.ConnectionError(f"refused {KEY}") from e
        with self.assertRaises(scribe.ScribeError) as cm:
            self.make_scribe(FakeSession(refuse)).transcribe(tone())
        self.assertEqual(str(cm.exception),
                         "network error (ConnectionError), WinError 10013, api.elevenlabs.io")

    def test_warm_up_sends_no_key_and_no_audio(self):
        session = FakeSession()
        sc = self.make_scribe(session)
        self.assertIsNotNone(sc.warm())
        self.assertEqual(session.gets, ["https://api.elevenlabs.io/"])
        self.assertEqual(session.posts, [])


class MakeScribe(Base):
    def test_off_without_a_key(self):
        self.assertIsNone(scribe.make_scribe(dict(CFG)))
        self.assertIn("cloud hearing: off (no ELEVENLABS_API_KEY", self.logs.text())

    def test_off_by_setting(self):
        for value in ("off", False, "OFF"):
            self.assertIsNone(scribe.make_scribe(dict(CFG, cloud=value)))
        self.assertIsNone(scribe.make_scribe(dict(CFG, cloud="deepgram")))

    def test_on_with_a_key(self):
        with mock.patch.object(scribe, "find_key", return_value=KEY), \
                mock.patch.object(scribe.Scribe, "start") as start:
            sc = scribe.make_scribe(dict(CFG))
        self.assertIsInstance(sc, scribe.Scribe)
        start.assert_called_once()
        self.assertIn("cloud hearing: ElevenLabs scribe_v3", self.logs.text())
        self.assertNotIn(KEY, self.logs.text())


# ------------------------------------------------------------------ the key
class KeyNeverLogged(ListenerBase):
    def test_key_is_not_in_logs_errors_repr_or_the_voice_log(self):
        echo = lambda n: Resp(401, {"detail": {"status": "invalid_api_key",
                                               "message": f"Invalid key {KEY}"}})
        boom = lambda n: (_ for _ in ()).throw(RuntimeError(f"weird failure with {KEY}"))
        for answer in (echo, boom, lambda n: Resp(body={"text": "Open YouTube."})):
            sc = self.make_scribe(FakeSession(answer))
            lis = self.make_listener()
            lis._finish(tone(), "open", self.make_app(sc), "Open YouTube.")
            self.assertNotIn(KEY, repr(sc))
            rows = (self.vdir / "index.jsonl").read_text("utf-8")
            self.assertIn('"scribe"', rows)
            self.assertNotIn(KEY, rows)
        with self.assertRaises(scribe.ScribeError) as e:
            self.make_scribe(FakeSession(echo)).transcribe(tone())
        self.assertNotIn(KEY, str(e.exception))
        self.assertIn("<key>", str(e.exception))
        self.assertIn("HTTP 401", self.logs.text())
        self.assertIn("weird failure with <key>", self.logs.text())
        self.assertNotIn(KEY, self.logs.text())


if __name__ == "__main__":
    unittest.main()
