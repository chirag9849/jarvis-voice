"""Round 2 audit fixes for the Suite (2026-12-03): release candidates, a half-made venv, key names that redirect
traffic, linked folders. Fakes only: nothing here runs a process or touches the registry."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from suite import updates
from suite.contract import load_parts
from suite.layout import Layout
from suite.plan import apply_plan, build_plan
from tests.suite_fakes import FakeWorld


def _part(folder: Path, pid="demo", keys=None):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "requirements.txt").write_text("x\n")
    data = {"id": pid, "title": "Demo", "about": "a", "requirements": "requirements.txt",
            "start": ["python", "-m", pid], "running": {"kind": "process", "value": pid}, "platforms": ["windows"]}
    if keys is not None:
        data["keys"] = keys
    (folder / "suite.json").write_text(json.dumps(data))


class NewerTag(unittest.TestCase):
    def test_rc_is_not_newer_than_final(self):
        self.assertFalse(updates.newer_tag("v0.1.4-rc1", "v0.1.4"))
        self.assertTrue(updates.newer_tag("v0.1.4", "v0.1.4-rc1"))

    def test_same_version_other_spelling(self):
        self.assertFalse(updates.newer_tag("v2.0", "v2"))

    def test_plain_versions(self):
        self.assertTrue(updates.newer_tag("v0.1.5", "v0.1.4"))
        self.assertTrue(updates.newer_tag("v0.10.0", "v0.9.9"))
        self.assertFalse(updates.newer_tag("v0.1.3", "v0.1.4"))


class HalfMadeVenv(unittest.TestCase):
    def test_half_made_venv_is_made_again(self):
        root = Path(tempfile.mkdtemp())
        _part(root / "demo")
        layout = Layout(root)
        exe = layout.venv_python("demo", "windows")
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        parts, _ = load_parts(root)
        w = FakeWorld()
        apply_plan(w, build_plan(parts, layout, "windows"), layout, parts, say=lambda *_: None)
        self.assertTrue([r for r in w.ran if "venv" in r["argv"]])


class KeyNames(unittest.TestCase):
    def test_traffic_redirecting_names_are_refused(self):
        for env in ("HTTPS_PROXY", "SSL_CERT_FILE", "PIP_INDEX_URL", "PYTHONSAFEPATH", "ANTHROPIC_BASE_URL",
                    "REQUESTS_CA_BUNDLE", "NODE_OPTIONS"):
            with self.subTest(env=env):
                root = Path(tempfile.mkdtemp())
                _part(root / "demo", keys=[{"env": env, "need": "optional", "why": "x"}])
                parts, problems = load_parts(root)
                self.assertEqual(parts, [])
                self.assertTrue(problems)

    def test_real_key_names_still_pass(self):
        keys = [{"env": e, "need": "optional", "why": "x"} for e in
                ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "JARVIS_TELEGRAM_TOKEN", "JARVIS_SINRIC_API_KEY")]
        root = Path(tempfile.mkdtemp())
        _part(root / "demo", keys=keys)
        parts, problems = load_parts(root)
        self.assertEqual(problems, [])
        self.assertEqual(len(parts), 1)


class LinkedFolders(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks here")
    def test_a_link_back_to_the_pack_is_not_listed(self):
        root = Path(tempfile.mkdtemp())
        _part(root / "demo")
        try:
            os.symlink(root, root / "loop")
        except OSError:
            self.skipTest("cannot make a symlink")
        parts, problems = load_parts(root)
        self.assertEqual([p.id for p in parts], ["demo"])
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
