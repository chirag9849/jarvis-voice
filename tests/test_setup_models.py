"""scripts/setup_models.py: --help, and the size question (no network, no downloads)."""
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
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

    def test_core_and_backup_are_split(self):
        core, backup = self.names(sm.ITEMS), self.names(sm.BACKUP)
        self.assertFalse([n for n in core if "Qwen3-4B" in n or "llama" in n.lower()])
        self.assertEqual(len(backup), 3)
        self.assertTrue(any(n.endswith(".gguf") for n in backup))
        self.assertEqual(sum(1 for n in backup if n.endswith(".zip")), 2)
        self.assertIn("hey_jarvis.onnx", core)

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

    def test_backup_flag_adds_the_backup_set(self):
        got = self.fetched(["--yes", "--backup"])
        self.assertEqual(sorted(got), sorted(self.names(sm.ITEMS) + self.names(sm.BACKUP)))

    def test_remove_backup_deletes_only_its_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            models, runtime, cache = root / "models", root / "runtime", root / "downloads"
            (runtime / "llama").mkdir(parents=True)
            (runtime / "llama" / "llama-server.exe").write_bytes(b"x")
            (runtime / "llama" / ".done-x.zip").write_bytes(b"x")
            (runtime / "other").mkdir()
            (runtime / "other" / "keep.txt").write_text("k")
            models.mkdir()
            gguf = models / sm._name(sm.BACKUP[0][0])
            gguf.write_bytes(b"x")
            (models / "hey_jarvis.onnx").write_bytes(b"x")
            (models / "silero_vad.onnx").write_bytes(b"x")
            cache.mkdir()
            (cache / (sm._name(sm.BACKUP[0][0]) + ".part")).write_bytes(b"x")
            (cache / "other.tar.bz2").write_bytes(b"x")
            backup = [(u, (models if k == "file" else runtime / "llama"), k) for u, _, k in sm.BACKUP]
            with mock.patch.object(sm, "MODELS", models), mock.patch.object(sm, "RUNTIME", runtime), \
                    mock.patch.object(sm, "CACHE", cache), mock.patch.object(sm, "BACKUP", backup), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(sm.main(["--remove-backup"]), 0)
                self.assertEqual(sm.main(["--remove-backup"]), 0)          # again: nothing to remove, still fine
            self.assertFalse(gguf.exists())
            self.assertFalse((runtime / "llama").exists())
            self.assertFalse((cache / (gguf.name + ".part")).exists())
            self.assertTrue((models / "hey_jarvis.onnx").exists())         # the core models stay
            self.assertTrue((models / "silero_vad.onnx").exists())
            self.assertTrue((runtime / "other" / "keep.txt").exists())
            self.assertTrue((cache / "other.tar.bz2").exists())

    def test_remove_backup_never_downloads(self):
        with mock.patch.object(sm, "install") as install, mock.patch.object(sm, "remove_backup", return_value=0), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(sm.main(["--remove-backup", "--yes"]), 0)
        install.assert_not_called()


if __name__ == "__main__":
    unittest.main()
