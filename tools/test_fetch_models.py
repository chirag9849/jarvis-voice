"""Tests for tools/fetch_models.py with a fake downloader. No network."""
import bz2
import hashlib
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_models as fm  # noqa: E402


def fake_tar(dest: Path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        data = b"model"
        info = tarfile.TarInfo("pack/model.onnx")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    dest.write_bytes(bz2.compress(buf.getvalue()))


class FetchModelsTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name) / "models"
        self.lines, self.calls = [], []

    def tearDown(self):
        self._t.cleanup()

    def fake(self, url, dest):
        self.calls.append(url)
        if url.endswith(".tar.bz2"):
            fake_tar(Path(dest))
        else:
            Path(dest).write_bytes(b"x")

    def go(self, *argv):
        return fm.run(list(argv), models_dir=self.dir, downloader=self.fake, out=self.lines.append)

    def test_table_lists_sizes_and_downloads_nothing(self):
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.calls, [])
        text = "\n".join(self.lines)
        self.assertIn("silero-vad", text)
        self.assertIn("stay on the PC", text)

    def test_get_downloads_a_file_then_skips_it(self):
        self.assertEqual(self.go("--get", "silero-vad"), 0)
        self.assertTrue((self.dir / "silero_vad.onnx").exists())
        self.assertEqual(self.go("--get", "silero-vad"), 0)
        self.assertEqual(len(self.calls), 1)

    def test_get_unpacks_an_archive_and_skips_next_time(self):
        self.assertEqual(self.go("--get", "parakeet-tdt-0.6b-v2"), 0)
        self.assertTrue((self.dir / "pack" / "model.onnx").exists())
        self.go("--get", "parakeet-tdt-0.6b-v2")
        self.assertEqual(len(self.calls), 1)

    def test_v3_comes_from_the_fixed_files(self):
        digest = hashlib.sha256(b"x").hexdigest()
        fixed = {"parakeet-tdt-0.6b-v3": ("https://fixed/", {"test_wavs/en.wav": digest, "tokens.txt": digest})}
        with mock.patch.dict(fm.FIXED, fixed):
            self.assertEqual(self.go("--get", "parakeet-tdt-0.6b-v3"), 0)
            self.assertEqual(self.go("--get", "parakeet-tdt-0.6b-v3"), 0)      # the marker: not again
        self.assertEqual(self.calls, ["https://fixed/test_wavs/en.wav", "https://fixed/tokens.txt"])
        self.assertTrue((self.dir / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" / "tokens.txt").exists())

    def test_an_archive_that_is_not_the_expected_one_is_deleted(self):
        self.assertEqual(self.go("--get", "parakeet-tdt-0.6b-v3"), 1)      # the fake one
        self.assertFalse((self.dir / "pack").exists())
        self.assertFalse(list(self.dir.rglob("*.tar.bz2")))

    def test_never_fetches_personal_files(self):
        for name in ("hey_jarvis.onnx", "voiceprint.npz", "data", "memory"):
            self.assertEqual(self.go("--get", name), 2)
        self.assertEqual(self.calls, [])
        self.assertFalse(any(is_personal_in_table for is_personal_in_table in
                             (fm.is_personal(n) for n in fm.MODELS)))

    def test_unknown_name_and_failed_download(self):
        self.assertEqual(self.go("--get", "nope"), 2)
        def boom(url, dest):
            raise OSError("offline")
        r = fm.run(["--get", "silero-vad"], models_dir=self.dir, downloader=boom, out=self.lines.append)
        self.assertEqual(r, 1)


if __name__ == "__main__":
    unittest.main()
