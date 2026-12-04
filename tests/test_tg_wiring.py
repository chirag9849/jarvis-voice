"""Telegram tap buttons and voice notes, as wired in jarvis/telegram_link.py (design note). Fake button and voice modules only: no network, no real data."""
from __future__ import annotations

import types
import unittest
from unittest import mock

from jarvis import telegram_link as tg
from test_telegram_link import Base

MARK = {"inline_keyboard": [[{"text": "Pause", "callback_data": "b:x1"}]]}


class FakeButtons:
    def __init__(self):
        self.after_calls = []
        self.known = {"b:x1": "pause"}

    def enabled(self):
        return True

    def options(self, question):
        if question.startswith("Which"):
            return {"inline_keyboard": [[{"text": "A", "callback_data": "b:a"}]]}
        return None

    def after(self, text, reply, last):
        self.after_calls.append((text, reply, last))
        return MARK

    def resolve(self, data):
        return self.known.get(data)

    def remote(self):
        return {"inline_keyboard": [[{"text": "Next", "callback_data": "b:n"}]]}

    def home_keyboard(self):
        return {"keyboard": [[{"text": "play Spotify"}]], "is_persistent": True}


class Heard:
    def __init__(self, text, via="scribe", ms=900):
        self.text, self.via, self.ms, self.alt, self.hindi, self.language = \
            text, via, ms, None, None, "en"


class FakeVoice:
    def __init__(self, result):
        self.result = result
        self.heard = []

    def enabled(self):
        return True

    def accept(self, msg):
        if msg.get("voice"):
            return (msg["voice"]["file_id"], "audio/ogg")
        if msg.get("video_note"):
            return "Round videos aren't supported. Send a voice note."
        return ""

    def hear(self, file_id, mime, fetch):
        self.heard.append((file_id, mime))
        return self.result


class WiringBase(Base):
    def setUp(self):
        super().setUp()
        tg._save({"chat_id": 777})
        tg._st["hooks"] = self.hooks
        self.b = FakeButtons()
        self.pb = mock.patch.object(tg, "_buttons", return_value=self.b)
        self.pb.start()

    def tearDown(self):
        self.pb.stop()
        super().tearDown()

    def voice_msg(self, file_id="f1", chat=777, **extra):
        m = {"chat": {"id": chat, "type": "private"}, "voice": {"file_id": file_id,
             "duration": 3}, "date": int(self.now[0])}
        m.update(extra)
        return {"update_id": 2, "message": m}

    def tap(self, data, chat=777, user=777):
        return {"update_id": 3, "callback_query": {"id": "q1", "data": data,
                "from": {"id": user}, "message": {"chat": {"id": chat}}}}


class ButtonTests(WiringBase):
    def test_reply_carries_the_buttons(self):
        tg.handle(self.msg("play Spotify"))
        (chat, text), = self.drained()
        self.assertEqual((chat, text), (777, "did: play Spotify"))
        self.assertEqual(text.markup, MARK)
        self.assertEqual(self.b.after_calls[0][:2], ("play Spotify", "did: play Spotify"))

    def test_last_remote_only_when_it_is_this_command(self):
        self.hooks.last_remote = {"text": "pause", "tool": "media", "args": {}, "ok": True}
        tg.handle(self.msg("play Spotify"))
        self.assertIsNone(self.b.after_calls[-1][2])
        self.hooks.last_remote = {"text": "next", "tool": "media", "args": {}, "ok": True}
        tg.handle(self.msg("next"))
        self.assertEqual(self.b.after_calls[-1][2]["tool"], "media")

    def test_a_question_gets_its_choices(self):
        self.hooks.run_command = lambda text, source: "Which profile? I see A or B"
        tg.handle(self.msg("play Netflix"))
        (_, text), = self.drained()
        self.assertEqual(text.markup["inline_keyboard"][0][0]["text"], "A")
        self.assertEqual(self.b.after_calls, [])

    def test_no_buttons_module_still_replies(self):
        with mock.patch.object(tg, "_buttons", return_value=None):
            tg.handle(self.msg("pause"))
        (_, text), = self.drained()
        self.assertIsNone(getattr(text, "markup", None))

    def test_a_tap_runs_its_words_and_answers(self):
        tg.handle(self.tap("b:x1"))
        self.assertEqual(self.hooks.commands, [("pause", "telegram")])
        self.assertEqual(tg._st["side"][-1], ("answerCallbackQuery", {"callback_query_id": "q1"}))
        (_, text), = self.drained()
        self.assertEqual(text, "pause\ndid: pause")

    def test_an_expired_tap_runs_nothing(self):
        tg.handle(self.tap("b:old"))
        self.assertEqual(self.hooks.commands, [])
        method, params = tg._st["side"][-1]
        self.assertEqual(method, "answerCallbackQuery")
        self.assertIn("expired", params["text"])

    def test_taps_from_anyone_else_are_ignored(self):
        tg.handle(self.tap("b:x1", chat=666, user=666))
        tg.handle(self.tap("b:x1", chat=777, user=666))
        self.assertEqual(self.hooks.commands, [])
        self.assertNotIn("side", tg._st)
        self.assertEqual(self.drained(), [])

    def test_taps_count_towards_the_rate_limit(self):
        for _ in range(12):
            tg.handle(self.tap("b:x1"))
        self.assertEqual(len(self.hooks.commands), 10)

    def test_menu_start_help(self):
        tg.handle(self.msg("/menu"))
        tg.handle(self.msg("/start"))
        tg.handle(self.msg("/help"))
        tg.handle(self.msg("/whatever"))
        a, b, c, d = [t for _, t in self.drained()]
        self.assertEqual(a.markup["inline_keyboard"][0][0]["text"], "Next")
        self.assertTrue(b.markup["is_persistent"])
        self.assertEqual(c, tg.HELP)
        self.assertIn("in words", d)
        self.assertEqual(self.hooks.commands, [])

    def test_send_loop_puts_markup_on_the_last_part_only(self):
        api = types.SimpleNamespace(calls=[])
        api.call = lambda m, p, t: api.calls.append((m, p))
        tg._st["send_api"] = api
        tg._stop.clear()
        tg._reply(777, "x" * 4500, MARK)
        tg._outbox.put((0, ""))

        def stop_after(*a, **k):
            tg._stop.set()
        with mock.patch.object(tg._outbox, "get", side_effect=[tg._outbox.get_nowait(),
                                                               tg.queue.Empty()]):
            with mock.patch.object(tg, "_stop") as st:
                st.is_set.side_effect = [False, False, True]
                tg._send_loop()
        sends = [p for m, p in api.calls if m == "sendMessage"]
        self.assertEqual(len(sends), 2)
        self.assertNotIn("reply_markup", sends[0])
        self.assertEqual(sends[1]["reply_markup"], MARK)


class VoiceTests(WiringBase):
    def run_voice(self, result, update=None):
        v = FakeVoice(result)
        with mock.patch.object(tg, "_voice", return_value=v):
            tg.handle(update or self.voice_msg())
        return v

    def test_heard_words_run_like_typed(self):
        v = self.run_voice(Heard("pause the music"))
        self.assertEqual(v.heard, [("f1", "audio/ogg")])
        self.assertEqual(self.hooks.commands, [("pause the music", "telegram")])
        (_, text), = self.drained()
        self.assertEqual(text, "Heard: \"pause the music\"\ndid: pause the music")
        self.assertEqual(text.markup, MARK)
        self.assertEqual(tg._st["side"][0][0], "sendChatAction")

    def test_could_not_hear_is_said(self):
        self.run_voice("I couldn't hear anything in that.")
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual([t for _, t in self.drained()], ["I couldn't hear anything in that."])

    def test_empty_hearing(self):
        self.run_voice(Heard("  "))
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual([t for _, t in self.drained()], ["I couldn't hear anything in that."])

    def test_unsupported_kind_replies(self):
        upd = {"update_id": 4, "message": {"chat": {"id": 777, "type": "private"},
               "video_note": {"file_id": "v"}, "date": int(self.now[0])}}
        self.run_voice(Heard("x"), upd)
        self.assertIn("Round videos", self.drained()[0][1])

    def test_forwarded_voice_never_runs(self):
        v = self.run_voice(Heard("delete everything"),
                           self.voice_msg(forward_origin={"type": "user"}))
        self.assertEqual(v.heard, [])
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual([t for _, t in self.drained()], [tg.NOT_TYPED])

    def test_other_chats_and_old_notes_are_ignored(self):
        v = self.run_voice(Heard("pause"), self.voice_msg(chat=666))
        upd = self.voice_msg()
        upd["message"]["date"] = int(self.now[0]) - 500
        with mock.patch.object(tg, "_voice", return_value=v):
            tg.handle(upd)
        self.assertEqual(v.heard, [])
        self.assertEqual(self.drained(), [])

    def test_a_hearing_error_is_one_line(self):
        v = FakeVoice(None)
        v.hear = mock.Mock(side_effect=RuntimeError("x"))
        with mock.patch.object(tg, "_voice", return_value=v):
            tg.handle(self.voice_msg())
        self.assertEqual(self.hooks.commands, [])
        self.assertIn("couldn't hear", self.drained()[0][1])

    def test_voice_off(self):
        with mock.patch.object(tg, "_voice", return_value=None):
            tg.handle(self.voice_msg())
        self.assertIn("aren't on", self.drained()[0][1])

    def test_voice_counts_once_for_the_rate(self):
        for _ in range(12):
            self.run_voice(Heard("next"))
        self.assertEqual(len(self.hooks.commands), 10)

    def test_too_long_heard(self):
        self.run_voice(Heard("play " + "x" * 400))
        self.assertEqual(self.hooks.commands, [])
        self.assertIn("too long", self.drained()[0][1])

    def test_allowed_twice_in_a_note_without_full_access(self):
        tg._cfg["full_access"] = False
        self.run_voice(Heard("delete it allowed allowed"))
        self.assertEqual(self.hooks.commands, [])

    def test_fetch_uses_getfile_then_download(self):
        api = mock.Mock()
        api.call.return_value = {"file_path": "voice/file_1.oga"}
        api.download.return_value = b"OggS"
        tg._st["api"] = api
        self.assertEqual(tg._fetch("f1"), b"OggS")
        api.call.assert_called_once_with("getFile", {"file_id": "f1"}, 10)
        api.download.assert_called_once_with("voice/file_1.oga")


class DownloadTests(unittest.TestCase):
    def test_bad_paths_are_refused_before_any_request(self):
        api = tg.Api("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw")
        with mock.patch.object(tg.http.client, "HTTPSConnection") as conn:
            for bad in ("../x", "a b", "", "x?y=1"):
                with self.assertRaises(tg.ApiError):
                    api.download(bad)
            conn.assert_not_called()

    def test_size_cap_and_masked_errors(self):
        token = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
        api = tg.Api(token)
        resp = mock.Mock(status=200)
        resp.read.return_value = b"x" * 11
        with mock.patch.object(tg.http.client, "HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value = resp
            with self.assertRaises(tg.ApiError):
                api.download("voice/a.oga", limit=10)
            path = conn.return_value.request.call_args[0][1]
            self.assertTrue(path.startswith("/file/bot"))
            conn.return_value.request.side_effect = OSError(f"failed for {token}")
            with self.assertRaises(tg.ApiError) as e:
                api.download("voice/a.oga")
            self.assertNotIn(token.split(":")[1], str(e.exception))


class AppHooksLastRemote(unittest.TestCase):
    def make(self, result=None, error=None):
        from jarvis import apphooks
        app = mock.Mock()
        app._busy.acquire.return_value = True
        app._decide_words.return_value = ("media", {"action": "pause"})
        if error is not None:
            app._run_decided.side_effect = error
        else:
            app._run_decided.return_value = result
        h = apphooks.AppHooks(app)
        h._unrefused = lambda text, d: d
        h._args_refusal = lambda d: None
        h._needs_screen = lambda d: False
        return h

    def test_recorded_and_ok(self):
        h = self.make("Paused Spotify.")
        self.assertEqual(h._run_remote("pause"), "Paused Spotify.")
        self.assertEqual((h.last_remote["text"], h.last_remote["tool"], h.last_remote["ok"]),
                         ("pause", "media", True))

    def test_tool_error_logs_a_failure_for_selflearn(self):
        from jarvis import tools
        h = self.make(error=tools.ToolError("Spotify isn't open."))
        with self.assertLogs("jarvis.hooks", level="INFO") as lg:
            self.assertEqual(h._run_remote("pause"), "Spotify isn't open.")
        self.assertTrue(any("the command failed" in m for m in lg.output))
        self.assertFalse(h.last_remote["ok"])

    def test_failed_result_logs_a_failure(self):
        from jarvis import tools
        h = self.make(tools.Failed("Couldn't find it."))
        with self.assertLogs("jarvis.hooks", level="INFO") as lg:
            h._run_remote("play the thing")
        self.assertTrue(any("the command failed (Failed)" in m for m in lg.output))
        self.assertFalse(h.last_remote["ok"])


if __name__ == "__main__":
    unittest.main()
