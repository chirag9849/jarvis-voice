"""data/apps.json (the Start menu app list) can never stop Jarvis from starting
(2026-12-02: a file cut off by a stop mid-write raised JSONDecodeError in Tools())."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import tools


class _NoIndex:
    def refresh_in_background(self):
        pass


class AppsFileTest(unittest.TestCase):
    def make(self, text: str | None):
        d = Path(tempfile.mkdtemp())
        if text is not None:
            (d / "apps.json").write_text(text, encoding="utf-8")
        with mock.patch.object(tools, "DATA_DIR", d), \
                mock.patch.object(tools.Tools, "_refresh_apps", lambda self: None), \
                mock.patch.object(tools, "FileIndex", _NoIndex):
            return tools.Tools({}, None)

    def test_a_cut_off_file_starts_with_no_apps(self):
        t = self.make('[{"Name": "Brave", "AppID": "Bra')
        self.assertEqual(t._apps, [])

    def test_wrong_shapes_are_dropped(self):
        self.assertEqual(self.make('"just text"')._apps, [])
        self.assertEqual(self.make("").__dict__["_apps"], [])
        got = self.make(json.dumps([{"Name": "Brave", "AppID": "b"}, 3, {"AppID": "x"}]))._apps
        self.assertEqual(got, [{"Name": "Brave", "AppID": "b"}])

    def test_a_good_file_and_no_file(self):
        self.assertEqual(self.make(json.dumps([{"Name": "VLC", "AppID": "v"}]))._apps,
                         [{"Name": "VLC", "AppID": "v"}])
        self.assertEqual(self.make(None)._apps, [])

    def test_the_refresh_writes_a_whole_file(self):
        d = Path(tempfile.mkdtemp())
        t = tools.Tools.__new__(tools.Tools)
        t._apps, t._apps_file = [], d / "apps.json"
        out = mock.Mock(stdout=json.dumps([{"Name": "Spotify", "AppID": "s"}]))
        with mock.patch.object(tools.subprocess, "run", return_value=out), \
                mock.patch.object(tools.subprocess, "CREATE_NO_WINDOW", 0, create=True):
            t._refresh_apps()
        self.assertEqual(json.loads((d / "apps.json").read_text("utf-8")),
                         [{"Name": "Spotify", "AppID": "s"}])
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["apps.json"])


if __name__ == "__main__":
    unittest.main()
