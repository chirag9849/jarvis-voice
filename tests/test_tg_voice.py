"""Telegram voice notes (jarvis.tg_voice): fakes only. No network, no real key, no Whisper
server, no data/ files."""
import io
import time
import unittest
import wave
from types import SimpleNamespace
from unittest import mock

import numpy as np
import requests

from jarvis import scribe, spend, tg_voice

KEY = "sk_test_voice_note_key_0123456789"
CFG = {"cloud_model": "scribe_v3", "cloud_language": "", "cloud_app_terms": ["Jarvis", "Spotify"]}
OGG = b"OggS" + b"\x00" * 200


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body, self.text = status, body, ""

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class Session:
    def __init__(self, answer=None):
        self.posts = []
        self.answer = answer or (lambda: Resp(body={"text": "Play some music on Spotify.",
                                                    "language_code": "eng"}))

    def post(self, url, headers=None, data=None, files=None, timeout=None):
        self.posts.append({"url": url, "headers": headers, "data": list(data or []),
                           "files": files, "timeout": timeout})
        r = self.answer()
        if isinstance(r, Exception):
            raise r
        return r


class Whisper:
    def __init__(self, text="Play some music on Spotify", ready=True, delay=0.0, boom=None):
        self.ready, self.text, self.delay, self.boom = ready, text, delay, boom
        self.calls = []
        self.gaming = None

    def transcribe(self, audio, timeout=None, language=None, prompt=""):
        self.calls.append((len(audio), language))
        if self.boom:
            raise self.boom
        time.sleep(self.delay)
        return self.text


class Mem:
    def known_names(self):
        return ["Think School", "Kesariya", "a name that is far longer than twenty chars"]


def wav_bytes(seconds=1.0, rate=16000, channels=1):
    n = int(seconds * rate)
    a = (0.2 * np.sin(2 * np.pi * 220 * np.arange(n) / rate) * 32767).astype("<i2")
    if channels == 2:
        a = np.repeat(a, 2)
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(a.tobytes())
    return b.getvalue()


def fetcher(data):
    return lambda fid: data


class Base(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.sc = scribe.Scribe(CFG, key=KEY, session=self.session)
        self.rec = mock.patch.object(spend, "record").start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(tg_voice.disable)

    def on(self, **kw):
        base = dict(scribe=self.sc, whisper=None, local_only=lambda: False,
                    paused=lambda: False, memory=Mem(), gaming=lambda: False)
        base.update(kw)
        tg_voice.enable(None, **base)


class AcceptTests(Base):
    def setUp(self):
        super().setUp()
        self.on()

    def test_voice(self):
        m = {"voice": {"file_id": "F1", "mime_type": "audio/ogg", "duration": 5,
                       "file_size": 20000}}
        self.assertEqual(tg_voice.accept(m), ("F1", "audio/ogg"))

    def test_voice_without_mime_is_ogg(self):
        self.assertEqual(tg_voice.accept({"voice": {"file_id": "F"}}), ("F", "audio/ogg"))

    def test_audio_files(self):
        for mime in ("audio/mpeg", "audio/mp4", "audio/x-m4a", "audio/ogg", "audio/wav",
                     "audio/x-wav"):
            self.assertEqual(tg_voice.accept({"audio": {"file_id": "A", "mime_type": mime,
                                                       "duration": 30}}), ("A", mime), mime)

    def test_too_long(self):
        r = tg_voice.accept({"voice": {"file_id": "F", "duration": 61}})
        self.assertIsInstance(r, str)
        self.assertIn("too long", r)
        self.assertIsInstance(tg_voice.accept({"voice": {"file_id": "F", "duration": 60}}),
                              tuple)

    def test_too_big(self):
        r = tg_voice.accept({"audio": {"file_id": "F", "mime_type": "audio/mpeg",
                                       "duration": 20, "file_size": 2_000_001}})
        self.assertIn("too big", r)

    def test_unsupported_mime(self):
        r = tg_voice.accept({"audio": {"file_id": "F", "mime_type": "audio/midi"}})
        self.assertIsInstance(r, str)
        self.assertIn("audio/midi", r)

    def test_video_note(self):
        r = tg_voice.accept({"video_note": {"file_id": "V", "duration": 5}})
        self.assertIn("aren't supported", r)

    def test_no_audio(self):
        self.assertEqual(tg_voice.accept({"text": "hello"}), "")
        self.assertEqual(tg_voice.accept({"photo": [{"file_id": "x"}]}), "")
        self.assertEqual(tg_voice.accept({}), "")

    def test_config_limits(self):
        tg_voice.enable({"max_s": 10, "max_bytes": 1000}, scribe=self.sc)
        self.assertIn("too long", tg_voice.accept({"voice": {"file_id": "F", "duration": 11}}))
        self.assertIn("too big", tg_voice.accept({"voice": {"file_id": "F", "file_size": 1001}}))

    def test_disabled(self):
        tg_voice.enable({"enabled": False})
        self.assertFalse(tg_voice.enabled())
        self.assertIn("off", tg_voice.accept({"voice": {"file_id": "F"}}))
        self.assertEqual(tg_voice.accept({"text": "x"}), "")


class ScribeTests(Base):
    def test_success_request_shape(self):
        self.on()
        tg_voice.accept({"voice": {"file_id": "F", "mime_type": "audio/ogg", "duration": 6}})
        h = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertIsInstance(h, tg_voice.Heard)
        self.assertEqual((h.text, h.alt, h.hindi, h.via, h.language),
                         ("Play some music on Spotify.", None, None, "scribe", "eng"))
        p = self.session.posts[0]
        self.assertEqual(p["url"], scribe.URL)
        self.assertEqual(p["headers"], {"xi-api-key": KEY})
        name, body, ctype = p["files"]["file"]
        self.assertEqual((name, body, ctype), ("voice.ogg", OGG, "audio/ogg"))
        fields = dict((k, v) for k, v in p["data"] if k != "keyterms")
        self.assertEqual(fields["model_id"], "scribe_v3")
        self.assertNotIn("file_format", fields)       # an encoded file: no pcm hint
        self.assertNotIn("language_code", fields)     # detect
        self.assertLessEqual(p["timeout"], 6.0)

    def test_keyterms_limits(self):
        self.on()
        tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        terms = [v for k, v in self.session.posts[0]["data"] if k == "keyterms"]
        self.assertIn("Jarvis", terms)
        self.assertIn("Think School", terms)
        self.assertLessEqual(len(terms), 50)
        self.assertTrue(all(len(t) <= 20 for t in terms))
        self.assertNotIn("a name that is far longer than twenty chars", terms)

    def test_spend_charged(self):
        self.on()
        tg_voice.accept({"voice": {"file_id": "F", "duration": 30}})
        tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        args = self.rec.call_args.args
        self.assertEqual(args[0], "elevenlabs")
        self.assertEqual(args[1], "scribe_v3")
        self.assertEqual(args[2]["seconds"], 30.0)
        self.assertAlmostEqual(args[3], spend.scribe_cost(30, "scribe_v3", args[2]["keyterms"]))
        self.assertEqual(args[4], "telegram voice")

    def test_mp3_filename(self):
        self.on()
        tg_voice.hear("F", "audio/mpeg", fetcher(b"ID3" + b"\0" * 50))
        self.assertEqual(self.session.posts[0]["files"]["file"][0::2], ("audio.mp3", "audio/mpeg"))

    def test_hindi_letters_no_english(self):
        self.session.answer = lambda: Resp(body={"text": "सीधे मौत चलाओ", "language_code": "hin"})
        self.on()
        h = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertEqual(h.hindi, "सीधे मौत चलाओ")
        self.assertRegex(h.text, r"^[A-Za-z0-9 ,.'?!-]+$")
        self.assertEqual(h.language, "hin")

    def test_hindi_with_english_hearing(self):
        self.session.answer = lambda: Resp(body={"text": "सीधे मौत चलाओ", "language_code": "hin"})
        wh = Whisper("Play seedhe maut")
        self.on(whisper=wh)
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual(h.text, "Play seedhe maut")
        self.assertEqual(h.hindi, "सीधे मौत चलाओ")

    def test_both_hearings_alt(self):
        wh = Whisper("Play some music on spotify")
        self.on(whisper=wh)
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual(h.text, "Play some music on Spotify.")
        self.assertEqual(h.alt, "Play some music on spotify")
        self.assertEqual(h.via, "scribe+whisper")

    def test_empty_transcript(self):
        self.session.answer = lambda: Resp(body={"text": "  ", "language_code": "eng"})
        self.on()
        self.assertEqual(tg_voice.hear("F", "audio/ogg", fetcher(OGG)), tg_voice.NO_AUDIO)

    def test_empty_download(self):
        self.on()
        self.assertEqual(tg_voice.hear("F", "audio/ogg", fetcher(b"")), tg_voice.NO_AUDIO)
        self.assertEqual(self.session.posts, [])

    def test_fetch_fails(self):
        self.on()

        def boom(fid):
            raise OSError("down")
        r = tg_voice.hear("F", "audio/ogg", boom)
        self.assertIn("download", r)

    def test_key_not_in_reply_or_log(self):
        self.session.answer = lambda: Resp(500, {"detail": f"bad {KEY}"})
        self.on()
        with self.assertLogs("jarvis", "DEBUG") as lg:
            r = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertNotIn(KEY, r)
        self.assertNotIn(KEY, "\n".join(lg.output))


class FallbackTests(Base):
    def test_scribe_fails_whisper_hears(self):
        self.session.answer = lambda: Resp(503, {"detail": "busy"})
        self.on(whisper=Whisper("open spotify"))
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual((h.text, h.alt, h.via), ("open spotify", None, "whisper"))

    def test_scribe_timeout_whisper_hears(self):
        self.session.answer = lambda: requests.Timeout()
        self.on(whisper=Whisper("open spotify"))
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual(h.text, "open spotify")

    def test_scribe_fails_no_decoder(self):
        self.session.answer = lambda: Resp(503, {"detail": "busy"})
        self.on(whisper=Whisper())
        r = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertIsInstance(r, str)
        self.assertIn("internet hearing", r)
        self.assertIn("soundfile", r)

    def test_scribe_fails_decoded_but_no_local(self):
        self.session.answer = lambda: Resp(503, {"detail": "busy"})
        self.on(whisper=None)
        r = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertIn("didn't answer", r)

    def test_out_of_credit_pauses_and_falls_back(self):
        self.session.answer = lambda: Resp(402, {"detail": {"status": "payment_required",
                                                            "message": "insufficient credits"}})
        self.on(whisper=Whisper("pause"))
        with mock.patch.object(spend, "pause") as pause:
            h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        pause.assert_called_once()
        self.assertEqual(h.text, "pause")

    def test_spend_paused_skips_scribe(self):
        self.on(paused=lambda: True, whisper=Whisper("pause"))
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual((h.text, h.via), ("pause", "whisper"))
        self.assertEqual(self.session.posts, [])

    def test_paused_no_decoder_reply(self):
        self.on(paused=lambda: True)
        r = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertIn("out of credit", r)
        self.assertEqual(self.session.posts, [])

    def test_no_key(self):
        self.on(scribe=scribe.Scribe(CFG, key="", session=self.session))
        r = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertIn("no ElevenLabs key", r)
        self.assertEqual(self.session.posts, [])


class LocalTests(Base):
    def test_local_mode_with_wav(self):
        wh = Whisper("next song")
        self.on(local_only=lambda: True, whisper=wh)
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes(1.5)))
        self.assertEqual((h.text, h.via, h.alt), ("next song", "whisper", None))
        self.assertEqual(self.session.posts, [])
        self.assertEqual(wh.calls, [(24000, None)])           # 1.5 s at 16 kHz, English

    def test_local_mode_resamples_and_mixes_down(self):
        wh = Whisper("hi there")
        self.on(local_only=lambda: True, whisper=wh)
        tg_voice.hear("F", "audio/wav", fetcher(wav_bytes(1.0, rate=48000, channels=2)))
        self.assertEqual(wh.calls[0][0], 16000)

    def test_local_mode_no_decoder(self):
        self.on(local_only=lambda: True, whisper=Whisper())
        r = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertIn("local hearing", r)
        self.assertIn("soundfile", r)
        self.assertEqual(self.session.posts, [])

    def test_soundfile_decodes_ogg(self):
        sf = SimpleNamespace(read=lambda f, dtype=None, always_2d=None:
                             (np.zeros((48000, 2), np.float32), 48000))
        wh = Whisper("volume up")
        self.on(local_only=lambda: True, whisper=wh, soundfile=sf)
        h = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertEqual(h.text, "volume up")
        self.assertEqual(wh.calls[0][0], 16000)

    def test_soundfile_error_falls_to_wav_then_none(self):
        def bad(*a, **k):
            raise RuntimeError("no")
        self.on(local_only=lambda: True, whisper=Whisper(), soundfile=SimpleNamespace(read=bad))
        self.assertIsInstance(tg_voice.hear("F", "audio/ogg", fetcher(OGG)), str)
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual(h.text, "Play some music on Spotify")

    def test_gaming_no_whisper(self):
        wh = Whisper("next song")
        self.on(local_only=lambda: True, whisper=wh, gaming=lambda: True)
        r = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual(wh.calls, [])
        self.assertIsInstance(r, str)

    def test_whisper_not_ready_or_off(self):
        wh = Whisper("x", ready=False)
        self.on(local_only=True and (lambda: True), whisper=wh)
        self.assertIsInstance(tg_voice.hear("F", "audio/wav", fetcher(wav_bytes())), str)
        self.assertEqual(wh.calls, [])

    def test_whisper_game_flag(self):
        wh = Whisper("x")
        wh.gaming = "Game.exe"
        self.on(local_only=lambda: True, whisper=wh)
        self.assertIsInstance(tg_voice.hear("F", "audio/wav", fetcher(wav_bytes())), str)
        self.assertEqual(wh.calls, [])

    def test_parakeet_when_whisper_off(self):
        self.on(local_only=lambda: True, whisper=Whisper(ready=False),
                parakeet=lambda a: "stop the music")
        h = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertEqual((h.text, h.via), ("stop the music", "parakeet"))

    def test_whisper_made_up_text_dropped(self):
        self.on(local_only=lambda: True, whisper=Whisper("Thank you."))
        r = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertIsInstance(r, str)
        self.assertIn("couldn't hear", r)

    def test_whisper_error_is_not_fatal(self):
        self.on(local_only=lambda: True, whisper=Whisper(boom=RuntimeError("x")))
        self.assertIsInstance(tg_voice.hear("F", "audio/wav", fetcher(wav_bytes())), str)

    def test_decoded_empty_audio(self):
        self.on(local_only=lambda: True, whisper=Whisper(), decode=lambda d, m: np.zeros(0))
        self.assertIsInstance(tg_voice.hear("F", "audio/ogg", fetcher(OGG)), str)

    def test_decode_functions(self):
        self.on()
        a = tg_voice._decode(wav_bytes(2.0, rate=8000), "audio/wav")
        self.assertEqual(a.dtype, np.float32)
        self.assertEqual(len(a), 32000)
        self.assertIsNone(tg_voice._decode(OGG, "audio/ogg"))
        self.assertIsNone(tg_voice._decode(b"RIFFxxxxWAVEgarbage", "audio/wav"))


class TimeoutTests(Base):
    def test_slow_whisper_does_not_block_past_deadline(self):
        self.session.answer = lambda: Resp(503, {"detail": "busy"})
        self.on(whisper=Whisper("late", delay=1.0))
        with mock.patch.object(tg_voice, "DEADLINE_S", 0.3):
            t = time.monotonic()
            r = tg_voice.hear("F", "audio/wav", fetcher(wav_bytes()))
        self.assertLess(time.monotonic() - t, 0.9)
        self.assertIsInstance(r, str)

    def test_scribe_timeout_budget(self):
        self.on()
        with mock.patch.object(tg_voice, "DEADLINE_S", 2.0):
            tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertLessEqual(self.session.posts[0]["timeout"], 2.0)

    def test_never_raises(self):
        self.on(scribe=SimpleNamespace(has_key=True, keyterms=lambda m: [],
                                       transcribe_file=lambda *a, **k: 1 / 0,
                                       redact=lambda t: t))
        r = tg_voice.hear("F", "audio/ogg", fetcher(OGG))
        self.assertIsInstance(r, str)

    def test_disabled_hear(self):
        tg_voice.enable({"enabled": False})
        self.assertEqual(tg_voice.hear("F", "audio/ogg", fetcher(OGG)), tg_voice.OFF)


class ScribeFileTests(Base):
    def test_transcribe_file_paused_and_no_key(self):
        with self.assertRaises(scribe.ScribeError):
            scribe.Scribe(CFG, key="", session=self.session).transcribe_file(
                OGG, "v.ogg", "audio/ogg", 3)
        with mock.patch.object(spend, "paused", return_value=True):
            with self.assertRaises(scribe.ScribeError):
                self.sc.transcribe_file(OGG, "v.ogg", "audio/ogg", 3)
        self.assertEqual(self.session.posts, [])

    def test_keyterm_refusal_remembered(self):
        self.session.answer = lambda: Resp(422, {"detail": "bad terms"})
        with self.assertRaises(scribe.ScribeError):
            self.sc.transcribe_file(OGG, "v.ogg", "audio/ogg", 3, ["Jarvis"])
        self.session.answer = lambda: Resp(body={"text": "ok"})
        self.assertEqual(self.sc.transcribe_file(OGG, "v.ogg", "audio/ogg", 3, ["Jarvis"]),
                         ("ok", None))
        self.assertFalse([1 for k, v in self.session.posts[-1]["data"] if k == "keyterms"])


if __name__ == "__main__":
    unittest.main()
