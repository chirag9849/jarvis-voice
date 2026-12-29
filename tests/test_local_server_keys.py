"""25 December 2026: a web page in his browser could reach the model servers on 127.0.0.1 (they let
every origin in). whisper-server gets a secret path. Fakes only."""
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import numpy as np

from jarvis import brain, whisper


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Fake:
    """whisper-server's door: `path` as the real build checks it."""

    def __init__(self, path=None):
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                code = 200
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
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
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
                          (f"http://127.0.0.1:{free_port()}", whisper.requests.ConnectionError)):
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
