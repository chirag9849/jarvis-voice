"""data/install.json when two Suite commands write it at once (Fix while an update runs, or while the window reads
it), and when it is damaged. Every writer once used the same temporary name, install.json.tmp, so one writer moved
the other's file away and crashed with FileNotFoundError; a "selected" that was not a list crashed `status`."""
import json
import threading
import unittest
from pathlib import Path
from unittest import mock

from suite import cli, layout
from suite.layout import Layout, read_json, write_json
from suite.state import State

from tests.suite_fakes import FakeWorld, temp_root, write_part


class TwoWriters(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_writers_at_once_never_crash_and_leave_a_whole_file(self):
        errors = []

        def writer(n):
            state = State(Layout(self.root))
            for i in range(150):
                try:
                    state.set_part(f"p{n}", step=i)
                    state.read()
                except Exception as err:          # noqa: BLE001 - the test counts every kind
                    errors.append(repr(err))

        threads = [threading.Thread(target=writer, args=(n,)) for n in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        data = json.loads((self.root / "data" / "install.json").read_text(encoding="utf-8"))
        self.assertIsInstance(data["parts"], dict)
        self.assertEqual([p.name for p in (self.root / "data").iterdir()], ["install.json"])   # no temp left over

    def test_a_file_windows_holds_for_a_moment_is_read_and_replaced_once_it_is_free(self):
        path = self.root / "data" / "install.json"
        write_json(path, {"selected": ["jarvis"]})
        real_read, real_replace, calls = Path.read_text, layout.os.replace, {"read": 0, "replace": 0}

        def busy_read(p, *a, **kw):
            calls["read"] += 1
            if calls["read"] < 3:
                raise PermissionError(13, "the file is in use")
            return real_read(p, *a, **kw)

        def busy_replace(src, dst):
            calls["replace"] += 1
            if calls["replace"] < 3:
                raise PermissionError(13, "the file is in use")
            return real_replace(src, dst)

        with mock.patch.object(layout.time, "sleep"), mock.patch.object(Path, "read_text", busy_read):
            self.assertEqual(read_json(path), {"selected": ["jarvis"]})      # not None: that would wipe the state
        with mock.patch.object(layout.time, "sleep"), mock.patch.object(layout.os, "replace", busy_replace):
            write_json(path, {"selected": ["sb"]})
        self.assertEqual(read_json(path), {"selected": ["sb"]})
        self.assertEqual([p.name for p in path.parent.iterdir()], ["install.json"])

    def test_a_damaged_file_does_not_stop_the_window(self):
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis")
        (self.root / "data").mkdir()
        for bad in ({"selected": 5}, {"selected": "jarvis"}, {"parts": [1]}, [1, 2], {"selected": [1, None]}):
            (self.root / "data" / "install.json").write_text(json.dumps(bad), encoding="utf-8")
            code = cli.main(["--root", str(self.root), "status", "--json"], world=FakeWorld(),
                            suite_dir=self.root / "suite")
            self.assertEqual(code, 0, bad)


if __name__ == "__main__":
    unittest.main()
