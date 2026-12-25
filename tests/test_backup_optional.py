"""The backup brain is optional (2026-12-10): scripts/set_config.py edits one key and keeps the rest, and a Jarvis
whose backup model or llama.cpp server is not on the PC runs with the backup off (one log line, no load attempts).
Fake Claude, no llama-server, no files outside a temp folder."""
import importlib.util
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import brain, cloud_brain

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("set_config", ROOT / "scripts" / "set_config.py")
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)

SAMPLE = '''# my settings
[general]
browser = "x"   # keep me

[llm]
backend = "claude"
backup = "on_demand"      # the local brain
names = []

[cleanup]
enabled = false
'''


class SetConfigTests(unittest.TestCase):
    def test_only_the_named_key_changes(self):
        new = sc.edit(SAMPLE, "llm", "backup", "off")
        self.assertEqual(new.replace('backup = "off"  # the local brain', 'backup = "on_demand"      # the local brain'),
                         SAMPLE)
        self.assertIn('backup = "off"', new)

    def test_a_missing_key_or_section_is_added(self):
        new = sc.edit(SAMPLE, "llm", "claude_timeout", "8.0")
        self.assertIn("[llm]\nbackend", new)
        self.assertIn("claude_timeout = 8.0", new.split("[cleanup]")[0])
        self.assertTrue(new.endswith("enabled = false\n"))
        new = sc.edit(SAMPLE, "spend", "usd_to_inr", "88")
        self.assertTrue(new.rstrip().endswith("[spend]\nusd_to_inr = 88"))
        self.assertEqual(sc.edit("", "llm", "backup", "off").split(), ["[llm]", "backup", "=", '"off"'])

    def test_the_same_key_in_another_section_is_left_alone(self):
        text = '[a]\nbackup = "x"\n[llm]\nbackup = "on_demand"\n'
        new = sc.edit(text, "llm", "backup", "off")
        self.assertIn('[a]\nbackup = "x"', new)
        self.assertIn('[llm]\nbackup = "off"', new)

    def test_crlf_files_stay_crlf_and_write_is_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.toml"
            f.write_bytes(SAMPLE.replace("\n", "\r\n").encode())
            self.assertTrue(sc.set_key(f, "llm", "backup", "off"))
            raw = f.read_bytes()
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
            self.assertIn(b'backup = "off"', raw)
            self.assertFalse(sc.set_key(f, "llm", "backup", "off"))      # already: no rewrite
            self.assertFalse(list(Path(d).glob("*.tmp")))

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.toml"
            f.write_text(SAMPLE, encoding="utf-8")
            self.assertEqual(sc.main(["llm", "backup", "off", "--file", str(f)]), 0)
            self.assertIn('backup = "off"', f.read_text(encoding="utf-8"))
            self.assertEqual(sc.main(["llm", "bad key", "x", "--file", str(f)]), 2)
            self.assertEqual(sc.main(["llm"]), 2)


class MissingBackupTests(unittest.TestCase):
    def cfg(self, folder, **over):
        base = {"backup": "on_demand", "backup_model": str(Path(folder) / "models" / "q.gguf"),
                "server_exe": str(Path(folder) / "runtime" / "llama" / "llama-server.exe"), "port": 8775,
                "context": 8192}
        base.update(over)
        return base

    def test_backup_missing_names_the_first_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(brain.backup_missing(self.cfg(d)), "q.gguf")
            (Path(d) / "models").mkdir()
            (Path(d) / "models" / "q.gguf").write_bytes(b"x")
            self.assertEqual(brain.backup_missing(self.cfg(d)), "llama-server.exe")
            (Path(d) / "runtime" / "llama").mkdir(parents=True)
            (Path(d) / "runtime" / "llama" / "llama-server.exe").write_bytes(b"x")
            self.assertEqual(brain.backup_missing(self.cfg(d)), "")

    def start(self, folder, **over):
        b = cloud_brain.ClaudeBrain(self.cfg(folder, **over), client=mock.Mock())
        b.START_WAIT_S = 0.01
        with mock.patch.object(b, "_start_claude"), mock.patch.object(cloud_brain, "_user_env_key", lambda: ""):
            with self.assertLogs("jarvis", level=logging.INFO) as logs:
                logging.getLogger("jarvis").info("marker")
                b.start()
        return b, "\n".join(logs.output)

    def test_missing_model_means_backup_off_with_one_log_line(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cloud_brain.LocalBackup, "__init__") as init:
            b, log = self.start(d)
        self.assertEqual(b.backup_mode, "off")
        self.assertIsNone(b.backup)
        self.assertIsNone(b.backup_loader)
        init.assert_not_called()                          # nothing is ever built, so nothing tries to load
        self.assertEqual(log.count("isn't on this PC"), 1)
        self.assertIn("q.gguf", log)

    def test_present_files_keep_on_demand(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "models").mkdir()
            (Path(d) / "models" / "q.gguf").write_bytes(b"x")
            (Path(d) / "runtime" / "llama").mkdir(parents=True)
            (Path(d) / "runtime" / "llama" / "llama-server.exe").write_bytes(b"x")
            b, _ = self.start(d)
            self.assertEqual(b.backup_mode, "on_demand")
            self.assertIsNotNone(b.backup_loader)
            b.stop()

    def test_off_stays_off_and_a_missing_model_answers_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            b, _ = self.start(d, backup="off")
            self.assertIsNone(b.backup)
            b.claude_ok = False
            b.no_key = True
            out = b._decide("pause", None, {}, {})
            self.assertEqual(out[0], "answer")                # the existing one-line box message, not an error loop
            self.assertEqual(out[1]["text"], cloud_brain.NO_KEY)


if __name__ == "__main__":
    unittest.main()
