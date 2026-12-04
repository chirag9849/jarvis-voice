"""Telegram speed (2026-11-27, owner: "the buttons ... don't work as fast as typing"):
one kept-open connection per thread, the tap's answer on its own thread, the reply
connection opened while the command runs. Fake connections only: never the network."""
import http.client
import json
import tempfile
from pathlib import Path
import threading
import time
import unittest
from unittest import mock

from jarvis import telegram_link as tg


class FakeResp:
    def __init__(self, body=b'{"ok": true, "result": 1}', status=200, will_close=False):
        self.body, self.status, self.will_close = body, status, will_close
        self._closed = False

    def read(self, n=None):
        self._closed = True
        return self.body

    def isclosed(self):
        return self._closed


class FakeConn:
    made: list = []
    script: list = []          # per new connection: list of responses / exceptions

    def __init__(self, host, timeout=None):
        self.host, self.timeout = host, timeout
        self.sock = None
        self.closed = False
        self.requests = []
        self.connected = False
        self.plan = list(FakeConn.script.pop(0)) if FakeConn.script else []
        FakeConn.made.append(self)

    def connect(self):
        self.connected = True

    def request(self, verb, path, body=None, headers=None):
        self.requests.append((verb, path, body))

    def getresponse(self):
        item = self.plan.pop(0) if self.plan else FakeResp()
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        self.closed = True


class ApiKeepTests(unittest.TestCase):
    def setUp(self):
        FakeConn.made, FakeConn.script = [], []
        self.p = mock.patch.object(tg.http.client, "HTTPSConnection", FakeConn)
        self.p.start()
        self.api = tg.Api("123456:" + "a" * 35)

    def tearDown(self):
        self.p.stop()

    def test_calls_reuse_one_connection(self):
        for _ in range(3):
            self.assertEqual(self.api.call("sendMessage", {"text": "x"}, 10), 1)
        self.assertEqual(len(FakeConn.made), 1)
        self.assertEqual(len(FakeConn.made[0].requests), 3)
        self.assertFalse(FakeConn.made[0].closed)

    def test_an_idle_connection_is_replaced(self):
        self.api.call("getMe", {}, 10)
        self.api._keep_at -= tg.Api.KEEP_S + 1
        self.api.call("getMe", {}, 10)
        self.assertEqual(len(FakeConn.made), 2)
        self.assertTrue(FakeConn.made[0].closed)

    def test_a_kept_connection_the_server_closed_is_retried_once(self):
        FakeConn.script = [[FakeResp(), http.client.RemoteDisconnected("closed")], []]
        self.api.call("getMe", {}, 10)
        self.assertEqual(self.api.call("sendMessage", {"text": "hi"}, 10), 1)
        self.assertEqual(len(FakeConn.made), 2)
        self.assertEqual(len(FakeConn.made[1].requests), 1)

    def test_a_fresh_connection_failing_is_not_retried(self):
        FakeConn.script = [[ConnectionResetError("reset")]]
        with self.assertRaises(tg.ApiError):
            self.api.call("sendMessage", {"text": "hi"}, 10)
        self.assertEqual(len(FakeConn.made), 1)
        self.assertIsNone(self.api._keep)

    def test_a_timeout_is_never_retried(self):
        FakeConn.script = [[FakeResp(), TimeoutError("read timed out")]]
        self.api.call("getMe", {}, 10)
        with self.assertRaises(tg.ApiError):
            self.api.call("sendMessage", {"text": "hi"}, 10)
        self.assertEqual(len(FakeConn.made), 1)      # nothing sent twice

    def test_server_says_close(self):
        FakeConn.script = [[FakeResp(will_close=True)]]
        self.api.call("getMe", {}, 10)
        self.assertIsNone(self.api._keep)
        self.assertTrue(FakeConn.made[0].closed)

    def test_a_telegram_error_keeps_the_connection(self):
        body = json.dumps({"ok": False, "error_code": 400, "description": "bad"}).encode()
        FakeConn.script = [[FakeResp(body)]]
        with self.assertRaises(tg.ApiError) as e:
            self.api.call("sendMessage", {}, 10)
        self.assertEqual(e.exception.code, 400)
        self.assertIsNotNone(self.api._keep)

    def test_errors_never_show_the_token(self):
        tok = "123456:" + "a" * 35
        FakeConn.script = [[ConnectionResetError(f"boom {tok}")]]
        with self.assertRaises(tg.ApiError) as e:
            self.api.call("getMe", {}, 10)
        self.assertNotIn("a" * 35, str(e.exception))

    def test_warm_opens_ahead_and_the_call_uses_it(self):
        self.api.warm()
        self.assertTrue(FakeConn.made[0].connected)
        self.api.call("sendMessage", {"text": "x"}, 10)
        self.assertEqual(len(FakeConn.made), 1)

    def test_warm_skips_while_a_call_runs_or_one_is_fresh(self):
        self.api.call("getMe", {}, 10)
        self.api.warm()
        self.assertEqual(len(FakeConn.made), 1)
        with self.api._use:
            self.api._keep = None
            self.api.warm()
        self.assertEqual(len(FakeConn.made), 1)

    def test_warm_never_raises(self):
        with mock.patch.object(FakeConn, "connect", side_effect=OSError("no net")):
            self.api.warm()
        self.assertIsNone(self.api._keep)

    def test_abort_stops_reuse(self):
        self.api.call("getMe", {}, 10)
        kept = self.api._keep
        self.api.abort()
        self.assertTrue(kept.closed)
        self.api.warm()
        self.assertEqual(len(FakeConn.made), 1)

    def test_download_reuses_and_checks(self):
        FakeConn.script = [[FakeResp(), FakeResp(b"OggS...")]]
        self.api.call("getFile", {"file_id": "x"}, 10)
        self.assertEqual(self.api.download("voice/file_1.oga"), b"OggS...")
        self.assertEqual(len(FakeConn.made), 1)
        with self.assertRaises(tg.ApiError):
            self.api.download("../etc")
        FakeConn.script = [[FakeResp(b"x" * 11)]]
        self.api._drop()
        with self.assertRaises(tg.ApiError):
            self.api.download("voice/f.oga", limit=10)


class SideThreadTests(unittest.TestCase):
    """The tap's answer and the reply warm-up go to the side queue, never the poll
    thread, when the real transport is in use."""

    def setUp(self):
        tg.enable({})
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = mock.patch.object(tg, "FILE", Path(self.dir.name) / "telegram.json")
        self.tmp.start()
        self.addCleanup(self.cleanup)
        tg._save({"chat_id": 777})

        class Calls(tg.Api):
            def __init__(s, token):
                s.calls, s.warmed = [], 0
                s._aborted = False

            def call(s, method, params, timeout):
                s.calls.append((method, params))
                return True

            def warm(s, timeout=10.0):
                s.warmed += 1

            def abort(s):
                pass

        self.Calls = Calls
        self.poll, self.send, self.side = Calls("t"), Calls("t"), Calls("t")
        tg._st.update(api=self.poll, send_api=self.send, side_api=self.side)
        self.order = []

        class Hooks:
            last_remote = None

            def run_command(hs, text, source):
                self.order.append(("run", text))
                return "done"

        tg._st["hooks"] = Hooks()
        while not tg._side_q.empty():
            tg._side_q.get_nowait()

    def cleanup(self):
        self.tmp.stop()
        self.dir.cleanup()
        for q in (tg._side_q, tg._outbox):
            while not q.empty():
                q.get_nowait()
        tg._st.clear()

    def side_items(self):
        out = []
        while not tg._side_q.empty():
            out.append(tg._side_q.get_nowait())
        return out

    def test_a_tap_queues_its_answer_and_never_calls_on_the_poll_thread(self):
        with mock.patch.object(tg, "_buttons", return_value=mock.Mock(
                resolve=lambda d: "pause", options=lambda o: None, after=lambda *a: None)):
            tg.handle({"update_id": 1, "callback_query": {"id": "q9", "data": "b:x",
                       "from": {"id": 777}, "message": {"chat": {"id": 777}}}})
        self.assertEqual(self.poll.calls, [])
        self.assertEqual(self.order, [("run", "pause")])
        items = self.side_items()
        self.assertEqual(items[0], ("warm", {}))
        self.assertEqual(items[1], ("answerCallbackQuery", {"callback_query_id": "q9"}))

    def test_a_typed_command_warms_the_reply_connection(self):
        tg.handle({"update_id": 1, "message": {"chat": {"id": 777, "type": "private"},
                   "text": "pause", "date": int(time.time())}})
        self.assertEqual(self.side_items(), [("warm", {})])

    def test_someone_else_gets_nothing(self):
        tg.handle({"update_id": 1, "message": {"chat": {"id": 666, "type": "private"},
                   "text": "pause", "date": int(time.time())}})
        self.assertEqual(self.side_items(), [])

    def test_the_side_loop_answers_and_warms(self):
        tg._stop.clear()
        t = threading.Thread(target=tg._side_loop, daemon=True)
        t.start()
        tg._side_q.put(("warm", {}))
        tg._side_q.put(("answerCallbackQuery", {"callback_query_id": "q1"}))
        end = time.monotonic() + 2
        while not self.side.calls and time.monotonic() < end:
            time.sleep(0.01)
        tg._stop.set()
        tg._side_q.put(("", {}))
        t.join(3)
        tg._stop.clear()
        self.assertEqual(self.send.warmed, 1)
        self.assertEqual(self.side.calls, [("answerCallbackQuery", {"callback_query_id": "q1"})])
        self.assertEqual(self.poll.calls, [])


if __name__ == "__main__":
    unittest.main()
