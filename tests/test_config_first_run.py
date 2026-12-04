"""config.toml missing on a first run (2026-12-02): with EXAMPLE_FALLBACK on (the public
copy), Jarvis uses config.example.toml, the setup the README describes (Claude brain, no
private links), not the author's defaults. Off (the author's own install), a missing
config.toml runs on DEFAULTS, as it did before the public work."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import cloud_brain, config

EXAMPLE = Path(config.__file__).resolve().parent.parent / "config.example.toml"


class FirstRunConfigTest(unittest.TestCase):
    def root(self, *, toml: str | None = None, example: bool = True) -> Path:
        d = Path(tempfile.mkdtemp())
        if example:
            shutil.copy(EXAMPLE, d / "config.example.toml")
        if toml is not None:
            (d / "config.toml").write_text(toml, encoding="utf-8")
        return d

    def load(self, root: Path, fallback: bool = True) -> dict:
        with mock.patch.object(config, "ROOT", root), \
                mock.patch.object(config, "DATA_DIR", root / "data"), \
                mock.patch.object(config, "EXAMPLE_FALLBACK", fallback):
            return config.load_config()

    def test_authors_install_keeps_the_defaults_when_config_toml_is_missing(self):
        # His install (the flag off): no config.toml runs on DEFAULTS, never the example.
        cfg = self.load(self.root(), fallback=False)
        self.assertIsNone(config.LOADED_FROM)
        self.assertEqual(cfg, config.DEFAULTS)
        self.assertEqual(cfg["second_brain"]["enabled"], config.DEFAULTS["second_brain"]["enabled"])
        self.assertNotIn("usd_to_inr", cfg.get("spend", {}))   # only in the example
        # and his config.toml is read the same either way
        cfg = self.load(self.root(toml='[llm]\nbackend = "claude"\n'), fallback=False)
        self.assertEqual(config.LOADED_FROM.name, "config.toml")
        self.assertEqual(cfg["llm"]["backend"], "claude")

    def test_no_config_toml_uses_the_example(self):
        cfg = self.load(self.root())
        self.assertEqual(cfg["llm"]["backend"], "claude")
        self.assertIsInstance(cloud_brain.make_brain(cfg["llm"]), cloud_brain.ClaudeBrain)
        self.assertFalse(cfg["second_brain"]["enabled"])
        self.assertIn("overlay", cfg)                    # defaults still fill the rest

    def test_the_file_read_is_recorded_so_a_fallback_is_never_silent(self):
        root = self.root()
        self.load(root)
        self.assertEqual(config.LOADED_FROM.name, "config.example.toml")
        root = self.root(toml='[llm]\nbackend = "claude"\n')
        self.load(root)
        self.assertEqual(config.LOADED_FROM.name, "config.toml")
        self.load(self.root(example=False))
        self.assertIsNone(config.LOADED_FROM)

    def test_his_config_toml_wins_and_the_example_is_not_read(self):
        cfg = self.load(self.root(toml='[llm]\nbackend = "local"\n'))
        self.assertEqual(cfg["llm"]["backend"], "local")
        self.assertNotIn("usd_to_inr", cfg.get("spend", {}))   # only in the example

    def test_neither_file_gives_a_copy_of_the_defaults(self):
        cfg = self.load(self.root(example=False))
        cfg["llm"]["enabled"] = False                     # what --no-model does
        self.assertTrue(config.DEFAULTS["llm"]["enabled"])

    def test_changing_a_loaded_config_never_changes_the_defaults(self):
        cfg = self.load(self.root(toml='[llm]\nbackend = "claude"\n'))
        cfg["overlay"]["width"] = 1                       # a section the file didn't set
        self.assertEqual(config.DEFAULTS["overlay"]["width"], 760)

    def test_an_explicit_path_is_used_as_given(self):
        root = self.root()
        with mock.patch.object(config, "ROOT", root), \
                mock.patch.object(config, "DATA_DIR", root / "data"):
            cfg = config.load_config(root / "missing.toml")
        self.assertNotIn("backend", cfg["llm"])


if __name__ == "__main__":
    unittest.main()
