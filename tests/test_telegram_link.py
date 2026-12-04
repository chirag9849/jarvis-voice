"""Telegram link (jarvis/telegram_link.py): fake Telegram API, temp pairing file, fake
clocks. No network, ever."""
import logging
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import telegram_link as tg
from jarvis import tools

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


class FakeApi:
    """getUpdates hands out queued batches, else blocks like a long poll until abort()."""

    def __init__(self, token, fail=None):
        assert token == TOKEN
        self.updates: "queue.Queue[list]" = queue.Queue()
        self.sent = []
        self.calls = []
        self.fail = fail
        self._abort = threading.Event()

    def call(self, method, params, timeout):
        self.calls.append((method, dict(params)))
        if self.fail:
            raise self.fail
        if method == "sendMessage":
            self.sent.append((params["chat_id"], params["text"]))
            return {}
        if params.get("offset") == -1:
            return []
        try:
            return self.updates.get(timeout=0.01)
        except queue.Empty:
            self._abort.wait(min(timeout, 5))
            if self._abort.is_set():
                raise tg.ApiError("ConnectionAbortedError: aborted")
            return []

    def abort(self):
        self._abort.set()


class Hooks:
    def __init__(self):
        self.commands = []
        self.shown = []
        self.voice_notes = []         # heard=True: the words came from a voice note

    def run_command(self, text, source, heard=False):
        self.commands.append((text, source))
        self.voice_notes.append(heard)
        return f"did: {text}"

    def show(self, text, **kw):
        self.shown.append(text)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(tg, "FILE", Path(self.tmp.name) / "telegram.json")
        self.p.start()
        self.t = [1000.0]
        self.now = [1_800_000_000.0]
        self.away = [False]
        self.apis = []

        def api(token):
            a = FakeApi(token)
            self.apis.append(a)
            return a
        tg.enable({}, token=lambda: TOKEN, api=api, clock=lambda: self.t[0],
                  now=lambda: self.now[0], is_away=lambda: self.away[0], code=lambda: "482913")
        self.hooks = Hooks()

    def tearDown(self):
        tg.stop()
        self.p.stop()
        self.tmp.cleanup()
        while not tg._outbox.empty():
            tg._outbox.get_nowait()

    def msg(self, text, chat=777, kind="private", date=None):
        return {"update_id": 1, "message": {"chat": {"id": chat, "type": kind}, "text": text,
                                            "date": int(date if date is not None else self.now[0])}}

    def drained(self):
        out = []
        while not tg._outbox.empty():
            out.append(tg._outbox.get_nowait())
        return out


class PairingTests(Base):
    def test_pair_flow_and_other_chats_ignored(self):
        tg._st["hooks"] = self.hooks
        with mock.patch.object(tg, "running", return_value=True):
            self.assertEqual(tg.pair(), "Telegram pairing code: 482913. Send it to your bot within 5 minutes.")
            tg.handle(self.msg("111111", chat=666))                # wrong code: no reply
            tg.handle(self.msg("482913", chat=555, kind="group"))   # groups never pair
            self.assertIsNone(tg.paired_chat())
            tg.handle(self.msg("482 913", chat=777))
        self.assertEqual(tg.paired_chat(), 777)
        self.assertEqual(self.hooks.shown, ["Telegram is paired."])
        self.assertEqual([c for c, _ in self.drained()], [777])
        tg.handle(self.msg("pause the music", chat=666))
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual(self.drained(), [])

    def test_code_expires_and_five_wrong_cancel(self):
        with mock.patch.object(tg, "running", return_value=True):
            tg.pair()
            self.t[0] += 301
            tg.handle(self.msg("482913"))
            self.assertIsNone(tg.paired_chat())
            tg.pair()
            for _ in range(5):
                tg.handle(self.msg("000000", chat=9))
            tg.handle(self.msg("482913", chat=9))       # that chat had its five tries
            self.assertIsNone(tg.paired_chat())
            for c in range(10, 10 + tg.PAIR_TRIES_ALL):    # many chats together cancel the code
                tg.handle(self.msg("000000", chat=c))
            tg.handle(self.msg("482913"))
        self.assertIsNone(tg.paired_chat())

    def test_a_strangers_wrong_codes_never_cancel_his_pairing(self):
        with mock.patch.object(tg, "running", return_value=True):
            tg.pair()
            for _ in range(5):
                tg.handle(self.msg("000000", chat=9))
            tg.handle(self.msg("482913", chat=777))
        self.assertEqual(tg.paired_chat(), 777)

    def test_no_token(self):
        tg.enable({}, token=lambda: "")
        self.assertEqual(tg.pair(), tg.NO_TOKEN)
        self.assertEqual(tg.status(), tg.NO_TOKEN)
        self.assertFalse(tg.start(self.hooks))

    def test_unpair_and_status(self):
        tg._save({"chat_id": 777})
        with mock.patch.object(tg, "running", return_value=True):
            tg._st["state"] = "online"
            self.assertEqual(tg.status(), "Telegram is paired and listening.")
            self.assertEqual(tg.unpair(), "Telegram is unpaired. Messages from it are ignored now.")
            self.assertIsNone(tg.paired_chat())
            self.assertEqual(tg.status(), "Telegram is on but not paired. Say \"pair my Telegram\".")


class CommandTests(Base):
    def setUp(self):
        super().setUp()
        tg._save({"chat_id": 777})
        tg._st["hooks"] = self.hooks

    def test_command_runs_with_telegram_source_and_replies(self):
        tg.handle(self.msg("pause the music"))
        self.assertEqual(self.hooks.commands, [("pause the music", "telegram")])
        self.assertEqual(self.drained(), [(777, "did: pause the music")])

    def test_filters(self):
        # The "allowed" twice filter is the full_access = false rule since 2026-11-22
        # (with full access a typed "allowed, allowed" is his OK for a delete).
        tg._cfg["full_access"] = False
        tg.handle(self.msg("send hi to mom allowed allowed"))
        tg.handle(self.msg("x " * 200))
        tg.handle(self.msg("old one", date=self.now[0] - 500))
        tg.handle(self.msg("/start"))
        self.assertEqual(self.hooks.commands, [])
        replies = [t for _, t in self.drained()]
        self.assertEqual(len(replies), 3)
        self.assertIn("only counts when you say it at the PC", replies[0])

    def test_forwarded_messages_never_run(self):
        # Review 2026-11-22: a forwarded message (or one via a bot) is someone else's words.
        for key in ("forward_origin", "forward_from", "forward_from_chat", "via_bot"):
            m = self.msg("delete the old folder")
            m["message"][key] = {"id": 1}
            tg.handle(m)
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual([t for _, t in self.drained()], [tg.NOT_TYPED] * 4)

    def test_rate_limit(self):
        for i in range(13):
            tg.handle(self.msg(f"what time is it {i}"))
        self.assertEqual(len(self.hooks.commands), 10)
        self.assertEqual(sum("Too many" in t for _, t in self.drained()), 1)
        self.t[0] += 61
        tg.handle(self.msg("what time is it"))
        self.assertEqual(len(self.hooks.commands), 11)

    def test_forward_only_when_away_and_never_secrets(self):
        with mock.patch.object(tg, "running", return_value=True):
            self.assertFalse(tg.forward("Timer done"))
            self.away[0] = True
            self.assertTrue(tg.forward("Timer done"))
            self.assertFalse(tg.forward("Timer done"))             # same text twice: once
            self.assertFalse(tg.forward("Your OTP is 482913"))
            self.assertFalse(tg.forward("Copied back: 'Tr0ub4dor&3x!'"))
        self.assertEqual(self.drained(), [(777, "Timer done")])

    def test_match(self):
        for text, op in {"pair my telegram": "pair", "link my Telegram": "pair",
                         "is telegram connected": "status", "telegram status": "status",
                         "unpair telegram": "unpair"}.items():
            self.assertEqual(tg.match(text), ("telegram", {"op": op}), text)
        for text in ("open telegram", "send hi on telegram", "I need to pair my telegram later", ""):
            self.assertIsNone(tg.match(text), text)
        for c in tg.COMMANDS:
            for say in c["say"]:
                self.assertIsNotNone(tg.match(say), say)
        with self.assertRaises(tools.ToolError):
            tg.plan("telegram", {"op": "send"})


class ThreadTests(Base):
    def test_poll_reply_and_stop_fast(self):
        tg._save({"chat_id": 777})
        self.assertTrue(tg.start(self.hooks))
        poll_api, send_api, _side_api = self.apis
        poll_api.updates.put([self.msg("what's next") | {"update_id": 5}])
        end = time.monotonic() + 3
        while not send_api.sent and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(send_api.sent, [(777, "did: what's next")])
        t0 = time.monotonic()
        tg.stop()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertFalse(tg.running())

    def test_errors_back_off_quietly_and_token_never_logged(self):
        def api(token):
            a = FakeApi(token, fail=tg.ApiError(tg.mask(f"OSError: https://api.telegram.org/bot{TOKEN}/getUpdates", TOKEN)))
            self.apis.append(a)
            return a
        tg.enable({}, token=lambda: TOKEN, api=api, clock=lambda: self.t[0])
        with mock.patch.object(tg, "BACKOFF_S", (0.01, 0.01, 0.01)), \
                self.assertLogs(level="DEBUG") as cm:
            tg.start(self.hooks)
            end = time.monotonic() + 2
            while len(self.apis[0].calls) < 4 and time.monotonic() < end:
                time.sleep(0.01)
            tg.stop()
        logs = "\n".join(cm.output)
        self.assertGreaterEqual(len(self.apis[0].calls), 4)
        self.assertEqual(logs.count("can't reach Telegram"), 1)
        self.assertNotIn(TOKEN, logs)
        self.assertNotIn(TOKEN.split(":")[1], logs)

    def test_bad_token_stops(self):
        def api(token):
            a = FakeApi(token, fail=tg.ApiError("Telegram said 401: Unauthorized", code=401))
            self.apis.append(a)
            return a
        tg.enable({}, token=lambda: TOKEN, api=api, clock=lambda: self.t[0])
        tg.start(self.hooks)
        end = time.monotonic() + 2
        while tg._st.get("state") != "bad_token" and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIn("refused the bot token", tg.status())


class RealApiMaskTests(unittest.TestCase):
    def test_errors_from_the_real_transport_are_masked(self):
        class Conn:
            def __init__(self, host, timeout):
                self.sock = None

            def request(self, method, path, body=None, headers=None):
                raise OSError(f"cannot reach {path}")

            def close(self):
                pass
        with mock.patch.object(tg.http.client, "HTTPSConnection", Conn):
            api = tg.Api(TOKEN)
            with self.assertRaises(tg.ApiError) as cm:
                api.call("getUpdates", {}, 1)
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertNotIn(TOKEN.split(":")[1], str(cm.exception))
        self.assertIsNone(cm.exception.__cause__)
        self.assertNotIn(TOKEN, repr(api.__dict__.get("_conn")))

    def test_read_token_shape(self):
        with mock.patch.dict(tg.os.environ, {tg.TOKEN_VAR: "nonsense"}), \
                mock.patch.object(tg, "_user_env", return_value=""):
            self.assertEqual(tg.read_token(), "")
        with mock.patch.dict(tg.os.environ, {tg.TOKEN_VAR: TOKEN}):
            self.assertEqual(tg.read_token(), TOKEN)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
