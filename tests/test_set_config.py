"""scripts/set_config.py edits one key of config.toml and keeps the rest."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
