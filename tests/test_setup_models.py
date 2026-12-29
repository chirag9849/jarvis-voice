"""scripts/setup_models.py: --help, and the size question (no network, no downloads)."""
import hashlib
import importlib.util
import io
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("setup_models", ROOT / "scripts" / "setup_models.py")
sm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sm)


class SetupModelsTest(unittest.TestCase):
    def test_help_prints_usage_and_downloads_nothing(self):
        out = io.StringIO()
        with mock.patch.object(sm, "install") as install, redirect_stdout(out):
            self.assertEqual(sm.main(["--help"]), 0)
        install.assert_not_called()
        self.assertIn("--yes", out.getvalue())

    def test_plain_run_never_asks(self):
        # Not asked to ask: straight on.
        read = mock.Mock(side_effect=AssertionError("asked"))
        self.assertTrue(sm.confirm(sm.ITEMS, ask=False, interactive=True, read=read))

    def test_no_terminal_never_asks(self):
        read = mock.Mock(side_effect=AssertionError("asked"))
        self.assertTrue(sm.confirm(sm.ITEMS, ask=True, interactive=False, read=read))

    def test_ask_lists_sizes_and_takes_the_answer(self):
        with tempfile.TemporaryDirectory() as d:
            items = [("https://example.invalid/a.bin", Path(d), "file")]
            with mock.patch.object(sm, "_size", return_value=2_000_000_000), \
                    redirect_stdout(io.StringIO()) as out:
                self.assertFalse(sm.confirm(items, True, True, read=lambda _: "n"))
                self.assertTrue(sm.confirm(items, True, True, read=lambda _: "y"))
            self.assertIn("2.00 GB", out.getvalue())

    def test_yes_skips_the_question(self):
        with mock.patch.object(sm, "confirm", return_value=True) as confirm, \
                mock.patch.object(sm, "install", return_value="ok"), \
                redirect_stdout(io.StringIO()):
            sm.main(["--yes", "--ask"])
        self.assertFalse(confirm.call_args[0][1])

    def names(self, items):
        return [sm._name(u) for u, _, _ in items]

    def fetched(self, argv):
        got = []
        with mock.patch.object(sm, "install", side_effect=lambda url, d, k: got.append(sm._name(url)) or "ok"), \
                redirect_stdout(io.StringIO()):
            sm.main(argv)
        return got

    def test_default_and_yes_fetch_core_only(self):
        for argv in ([], ["--yes"]):
            got = self.fetched(argv)
            self.assertEqual(sorted(got), sorted(self.names(sm.ITEMS)))
            self.assertFalse([n for n in got if n.endswith(".gguf") or "llama" in n.lower()])

    def test_remove_backup_deletes_only_its_files(self):
        with tempfile.TemporaryDirectory() as d:
            root, elsewhere = Path(d) / "app", Path(d) / "elsewhere"
            models, runtime, cache = root / "models", root / "runtime", root / "downloads"
            llama, gguf = runtime / "llama", models / sm.BACKUP_MODEL
            for path in (llama / "llama-server.exe", llama / "ggml.dll", llama / f".done-{sm.BACKUP_ZIPS[0]}",
                         llama / "my-notes.txt", gguf, models / "hey_jarvis.onnx", cache / (gguf.name + ".part"),
                         cache / "other.tar.bz2", elsewhere / "llama-server.exe"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
            with mock.patch.object(sm, "ROOT", root), mock.patch.object(sm, "MODELS", models), \
                    mock.patch.object(sm, "RUNTIME", runtime), mock.patch.object(sm, "CACHE", cache), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(sm.main(["--remove-backup"]), 0)
                self.assertEqual(sm.main(["--remove-backup"]), 0)          # again: nothing to remove, still fine
                self.assertEqual(sorted(p.name for p in llama.iterdir()), ["my-notes.txt"])    # not ours: stays
                self.assertFalse(gguf.exists() or (cache / (gguf.name + ".part")).exists())
                self.assertTrue((models / "hey_jarvis.onnx").exists() and (cache / "other.tar.bz2").exists())
                if sys.platform == "win32":                                # nothing through a junction
                    import _winapi
                    shutil.rmtree(llama)
                    _winapi.CreateJunction(str(elsewhere), str(llama))
                    (cache / sm.BACKUP_ZIPS[0]).write_bytes(b"x")
                    self.assertEqual(sm.main(["--remove-backup"]), 0)
                    self.assertTrue((elsewhere / "llama-server.exe").exists())
                    os.rmdir(llama)

    def test_remove_backup_never_downloads(self):
        with mock.patch.object(sm, "install") as install, mock.patch.object(sm, "remove_backup", return_value=0), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(sm.main(["--remove-backup", "--yes"]), 0)
        install.assert_not_called()


class PinTests(unittest.TestCase):
    def test_both_fetchers_expect_the_same_files(self):
        sys.path.insert(0, str(ROOT / "tools"))
        self.addCleanup(sys.path.remove, str(ROOT / "tools"))
        import fetch_models as fm
        for name, digest in fm.SHA256.items():
            self.assertEqual(sm.SHA256[sm._name(fm.MODELS[name][2])], digest, name)
        self.assertEqual({sm._name(fm.MODELS[n][2]): v for n, v in fm.FIXED.items()},
                         {name: (base, files) for name, (base, _, files) in sm.FIXED.items()})
        for _, _, files in sm.FIXED.values():
            self.assertEqual(list(files)[-1], "tokens.txt")


class CutDownloadTests(unittest.TestCase):
    """A slow or dropping connection on a friend's PC: a local test server only, no real download."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for patch in (mock.patch.object(sm, "CACHE", self.root / "cache"), mock.patch.object(sm, "RETRY_WAIT_S", 0, create=True),
                      mock.patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, body, cuts):
        """Serves body; the first `cuts` answers stop after 1 MB more. Returns the address and the asked ranges."""
        asked = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
                asked.append(start)
                rest = body[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(rest)))
                self.end_headers()
                self.wfile.write(rest[:1 << 20] if len(asked) <= cuts else rest)
                self.close_connection = True

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/model.bin", asked

    def test_a_cut_download_goes_on_where_it_stopped(self):
        body = bytes(range(256)) * (3 * 4096)
        url, asked = self.serve(body, cuts=2)
        with redirect_stdout(io.StringIO()):
            sm.install(url, self.root / "models", "file")
        self.assertEqual((self.root / "models" / "model.bin").read_bytes(), body)
        self.assertEqual(asked, [0, 1 << 20, 2 << 20])

    def test_a_line_that_stays_down_ends_with_the_error(self):
        url, asked = self.serve(b"x" * (8 << 20), cuts=99)
        with redirect_stdout(io.StringIO()), self.assertRaises(Exception):
            sm.install(url, self.root / "models", "file")
        self.assertLessEqual(len(asked), 5)

    def test_an_archive_that_is_not_the_expected_one_is_deleted(self):
        url, _ = self.serve(b"another file", cuts=0)
        with mock.patch.dict(sm.SHA256, {"model.bin": "0" * 64}), \
                redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "SHA-256"):
            sm.install(url, self.root / "models", "tar")
        self.assertFalse((self.root / "cache" / "model.bin").exists())

    def fixed(self, base, digest):
        return mock.patch.dict(sm.FIXED, {"model.bin": (base, 0, {"encoder.int8.onnx": digest, "tokens.txt": digest})})

    def test_the_fixed_files_come_first_and_go_on_after_a_cut(self):
        body = bytes(range(256)) * (3 * 4096)
        url, asked = self.serve(body, cuts=1)
        base = url.removesuffix("model.bin")
        with self.fixed(base, hashlib.sha256(body).hexdigest()), redirect_stdout(io.StringIO()):
            sm.install(url, self.root / "models", "tar")
        self.assertEqual((self.root / "models" / "model.bin" / "tokens.txt").read_bytes(), body)
        self.assertEqual(asked, [0, 1 << 20, 0])            # two files, the archive never asked
        self.assertTrue((self.root / "models" / ".done-model.bin").exists())

    def test_the_archive_is_the_second_source(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:bz2") as t:
            info = tarfile.TarInfo("pack/model.onnx")
            info.size = 5
            t.addfile(info, io.BytesIO(b"model"))
        body = buf.getvalue()
        url, asked = self.serve(body, cuts=0)
        said = io.StringIO()
        with self.fixed(url.removesuffix("model.bin"), "0" * 64), \
                mock.patch.dict(sm.SHA256, {"model.bin": hashlib.sha256(body).hexdigest()}), redirect_stdout(said):
            sm.install(url, self.root / "models", "tar")
        self.assertEqual((self.root / "models" / "pack" / "model.onnx").read_bytes(), b"model")
        self.assertIn("trying the release page", said.getvalue())
        self.assertFalse((self.root / "models" / "model.bin" / "encoder.int8.onnx").exists())

    def test_a_damaged_archive_is_fetched_again_on_the_next_try(self):
        for kind in ("tar", "zip"):
            with self.subTest(kind=kind):
                url, _ = self.serve(b"not an archive", cuts=0)
                with redirect_stdout(io.StringIO()), self.assertRaises(Exception):
                    sm.install(url, self.root / "models", kind)
                self.assertFalse((self.root / "cache" / "model.bin").exists())


if __name__ == "__main__":
    unittest.main()
