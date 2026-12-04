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


if __name__ == "__main__":
    unittest.main()
