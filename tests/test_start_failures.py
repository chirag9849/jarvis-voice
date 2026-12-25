"""A start that fails before the box is up still says why (2026-12-02): the desktop
shortcut and the sign-in task run pythonw, which has no console, so a crash in main()
was invisible and jarvis.log held only the "launch" line."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import app, config


class StartFailureTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.notices = []
        self.handlers = list(app.log.handlers)
        self.hook = sys.excepthook
        self.addCleanup(self.restore)

    def restore(self):
        for h in list(app.log.handlers):
            if h not in self.handlers:
                h.close()
                app.log.removeHandler(h)
        sys.excepthook = self.hook

    def run_main(self, **patches):
        with mock.patch.object(app, "DATA_DIR", self.dir), \
                mock.patch.object(app, "_app_package", lambda: None), \
                mock.patch.object(app, "_notice",
                                  lambda cfg, text, error=True: self.notices.append(text)), \
                mock.patch.multiple(app, **patches):
            with self.assertRaises(SystemExit) as end:
                app.main(["--type"])
        return end.exception.code, (self.dir / "jarvis.log").read_text("utf-8")

    def test_a_typo_in_config_toml_is_logged_and_shown(self):
        bad = self.dir / "config.toml"
        bad.write_text('[audio]\ndevice = "My Mic\n', encoding="utf-8")   # no closing quote
        code, logged = self.run_main(load_config=lambda: config.load_config(bad))
        self.assertEqual(code, 1)
        self.assertIn("config.toml couldn't be read", logged)
        self.assertTrue(self.notices and "config.toml has a mistake" in self.notices[0])

    def test_a_failure_while_building_jarvis_is_logged_and_shown(self):
        boom = mock.Mock(side_effect=ValueError("damaged data file"))
        code, logged = self.run_main(load_config=lambda: config.load_config(
            self.dir / "none.toml"), _single_instance=lambda: True,
            _is_running=lambda name: False, Jarvis=boom)
        self.assertEqual(code, 1)
        self.assertIn("Jarvis couldn't start", logged)
        self.assertIn("damaged data file", logged)
        self.assertEqual(self.notices, ["Jarvis couldn't start. Try once more. If it fails again, the "
                                        "reason is in data/jarvis.log."])


if __name__ == "__main__":
    unittest.main()
