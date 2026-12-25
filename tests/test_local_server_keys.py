"""25 December 2026: a web page in his browser could reach the model servers on 127.0.0.1 (both let
every origin in). llama-server now gets a new key each start, whisper-server a secret path. Fakes only."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import numpy as np

from jarvis import brain, control_local, whisper


class Fake:
    """Both servers' doors: `key` (llama-server) or `path` (whisper-server) as the real builds check them."""

    def __init__(self, port=0, key=None, path=None):
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                code = 200
                if key and self.path != "/health" and self.headers.get("Authorization") != f"Bearer {key}":
                    code = 401
                if path and not self.path.startswith(path + "/"):
                    code = 404
                outer.seen.append((self.path, code))
                line = json.dumps({"choices": [], "usage": {"prompt_tokens": 7}, "text": "hello"})
                out = (f"data: {line}\n\ndata: [DONE]\n\n" if self.headers.get("Accept-Encoding") == "identity"
                       else line).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            do_GET = do_POST = answer
        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.http.daemon_threads = True
        self.port = self.http.server_port
        threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


class Proc:
    pid = 0

    def poll(self):
        return None


class Base(unittest.TestCase):
    def fake(self, **k):
        f = Fake(**k)
        self.addCleanup(f.close)
        return f

    def patch(self, *a, **k):
        p = mock.patch.object(*a, **k)
        self.addCleanup(p.stop)
        return p.start()


class LlamaKey(Base):
    def setUp(self):
        self.port = control_local.free_port()
        self.cfg = {"port": self.port, "server_exe": "x.exe", "model_path": "m.gguf", "context": 4096, "start_s": 5}
        self.started = []
        self.patch(brain, "_kill_with_parent")
        self.patch(brain, "_KEYS", {})

        def popen(args, env=None, **k):
            self.started.append((args, env["LLAMA_API_KEY"]))
            if len(self.started) == 1:
                self.server = self.fake(port=self.port, key=env["LLAMA_API_KEY"])
            return Proc()
        self.patch(brain.subprocess, "Popen", side_effect=popen)

    def test_every_request_carries_the_key_and_the_key_shows_nowhere(self):
        b = control_local.ControlServer(self.cfg, lambda: "the fixed part")
        with self.assertLogs("jarvis", "DEBUG") as logs:
            b.start(warm=False)
        args, key = self.started[0]
        self.assertGreaterEqual(len(key), 32)
        self.assertNotIn(key, " ".join(args) + " ".join(logs.output))
        self.assertNotIn(key, os.environ.values())
        self.assertEqual(b.prime(), 7)
        self.assertEqual(len(list(control_local._Line(b.url, {}).events())), 1)
        brain.Brain.prime(mock.Mock(url=b.url, system="s"))
        self.assertEqual({code for _, code in self.server.seen}, {200})
        self.assertEqual(brain.requests.post(b.url + "/v1/chat/completions", json={}).status_code, 401)

    def test_decide_carries_the_key(self):
        b = brain.Brain(self.cfg)
        b.start(warm=False)
        answer = mock.Mock(status_code=200)
        answer.json.return_value = {"choices": [{"message": {"content": '{"tool": "ignore", "args": {}}'}}]}
        with mock.patch.object(brain.requests, "post", return_value=answer) as post:
            b._ask_model("p", "hm")
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": f"Bearer {self.started[0][1]}"})

    def test_a_server_left_over_from_an_earlier_start_is_named(self):
        brain.Brain(self.cfg).start(warm=False)
        with self.assertRaisesRegex(RuntimeError, "left over"):
            brain.Brain(self.cfg).start(warm=False)      # the first one still holds the port
        self.assertNotEqual(self.started[0][1], self.started[1][1])


class WhisperPath(Base):
    AUDIO = np.zeros(1600, np.float32)

    def test_started_with_a_secret_path_that_no_log_line_shows(self):
        w = whisper.Whisper({"exe": "x.exe", "model": "m.bin"})
        self.patch(brain, "_kill_with_parent")
        popen = self.patch(whisper.subprocess, "Popen", return_value=Proc())
        with self.assertLogs("jarvis", "DEBUG") as logs:
            w._launch(whisper.ROOT / "m.bin", 1)
        args = popen.call_args.args[0]
        self.assertEqual(args[args.index("--request-path") + 1], w._secret)
        self.assertGreaterEqual(len(w._secret), 33)
        self.assertNotIn(w._secret, " ".join(logs.output))
        self.assertNotEqual(w._secret, whisper.Whisper({"exe": "x", "model": "m"})._secret)

    def test_requests_go_to_the_secret_path(self):
        w = whisper.Whisper({"exe": "x", "model": "m"})
        f = self.fake(path=w._secret)
        self.assertEqual(w._post(f"http://127.0.0.1:{f.port}", self.AUDIO, None, 5.0), "hello")
        self.assertEqual(f.seen, [(w._secret + "/inference", 200)])

    def test_errors_do_not_name_the_path(self):
        w = whisper.Whisper({"exe": "x", "model": "m"})
        other = self.fake(path="/other")
        for url, kind in ((f"http://127.0.0.1:{other.port}", whisper.requests.HTTPError),
                          (f"http://127.0.0.1:{control_local.free_port()}", whisper.requests.ConnectionError)):
            with self.assertRaises(kind) as e:
                w._post(url, self.AUDIO, None, 5.0)
            self.assertNotIn(w._secret, str(e.exception))
            self.assertIn("/inference", str(e.exception))

    def test_a_server_left_over_from_an_earlier_start_is_named(self):
        w = whisper.Whisper({"exe": "x", "model": "m"})
        old = self.fake(path="/earlier")
        with self.assertLogs("jarvis", "WARNING") as logs:
            self.assertFalse(w._wait_up(Proc(), f"http://127.0.0.1:{old.port}", 5.0))
        self.assertIn("left over", logs.output[0])


if __name__ == "__main__":
    unittest.main()
