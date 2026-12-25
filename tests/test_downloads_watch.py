"""jarvis.downloads_watch: "tell me when the download finishes" (2026-12-25). A made-up folder in
temp and a fake clock; the real Downloads folder, the box and the screen are never touched."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import catalog, control_gate, downloads_watch as dw, extras, idlereplay


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now, self.shown, self.away, self.game, self.idle = 1_000_000.0, [], False, False, 0.0
        hooks = SimpleNamespace(
            app=SimpleNamespace(is_away=lambda: self.away), busy=lambda: False, is_gaming=lambda: self.game,
            show=lambda text, **kw: self.shown.append(text),
            show_until_input=lambda text, **kw: self.shown.append("HELD " + text))
        for p in (mock.patch.object(dw, "folder", lambda: str(self.dir)),
                  mock.patch.object(dw, "clock", lambda: self.now),
                  mock.patch.object(dw, "_start"),                      # the test looks itself
                  mock.patch("jarvis.chats._full_screen", lambda: False),
                  mock.patch.object(idlereplay, "idle_input_seconds", lambda: self.idle)):
            p.start()
            self.addCleanup(p.stop)
        dw.enable({}, hooks=hooks)
        self.addCleanup(dw.stop)

    def put(self, name, size=10, ago=0.0):
        p = self.dir / name
        p.write_bytes(b"x" * size)
        os.utime(p, (self.now - ago,) * 2)
        return p

    def say(self, text="tell me when the download finishes"):
        got = dw.match(text)
        self.assertIsNotNone(got, text)
        return dw.plan(*got).run()

    def look(self, n=1):
        for _ in range(n):
            self.now += dw.CHECK_S
            going = dw.tick()
        return going


class Words(Base):
    WATCH = ["tell me when the download finishes", "Tell me when the download is done.", "let me know when my download's done",
             "Hey Jarvis, tell me once the download is finished", "notify me when the download completes",
             "tell me when it finishes downloading", "tell me when the file is downloaded",
             "when the download finishes, tell me", "download ho jaye to batana", "Jab download ho jaye toh mujhe bata dena.",
             "download khatam ho jaye to bata do", "download complete ho jaye to batana"]
    ALL = ["tell me when all downloads are done", "tell me when all the downloads finish",
           "let me know when both downloads are done", "saare download ho jaye to batana"]
    STOP = ["stop watching the download", "stop watching the downloads", "don't tell me about the download",
            "never mind the download"]
    NOT = ["tell me when this ends", "tell me when the movie is done", "download the file", "is the download done",
           "tell me when Website is done", "tell me when the download finishes and shut down the PC", "open downloads",
           "I will tell you when the download finishes", "show my downloads", "stop the download", "cancel the download",
           "tell me a joke", "tell me when it is done"]

    def test_words(self):
        for t in self.WATCH:
            self.assertEqual(dw.match(t), ("download_watch", {"do": "watch", "all": False}), t)
        for t in self.ALL:
            self.assertEqual(dw.match(t), ("download_watch", {"do": "watch", "all": True}), t)
        for t in self.STOP:
            self.assertEqual(dw.match(t), ("download_watch", {"do": "stop"}), t)
        for t in self.NOT:
            self.assertIsNone(dw.match(t), t)

    def test_no_module_before_it_takes_the_words(self):
        with mock.patch.object(extras, "_on", True):
            for t in [*self.WATCH, *self.ALL, *self.STOP]:
                got = extras.match(t, None)
                self.assertEqual(got and got[0], "download_watch", t)

    def test_two_hearings(self):
        self.assertIsNotNone(dw.match(self.WATCH[0], "tell me when the download finish is"))
        self.assertIsNone(dw.match(self.WATCH[0], "play some music"))
        self.assertIs(dw.match("stop watching the download", self.WATCH[0]), False)

    def test_wired(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.downloads_watch"], dw.ACTIONS)
        self.assertIsNone(control_gate.tool("download_watch", {"do": "watch"}, feature=True))


class Watching(Base):
    def test_none_running(self):
        self.put("old.zip")
        self.put("given up.iso.crdownload", ago=3 * 86400)
        self.put("left behind.tmp", ago=3600)
        self.assertEqual(self.say(), dw.NONE)
        self.assertFalse(self.look())
        self.assertEqual(self.shown, [])

    def test_finishes_under_its_real_name(self):
        p = self.put("Unconfirmed 4711.crdownload")
        self.assertEqual(self.say(), "I'll tell you when the download is done.")
        self.assertTrue(self.look(3))
        self.assertEqual(self.shown, [])
        p.rename(self.dir / "setup.exe")
        self.assertFalse(self.look())
        self.assertEqual(self.shown, ["setup.exe is downloaded."])

    def test_takes_the_place_of_an_older_file(self):
        self.put("report.pdf", 5, ago=500)
        p = self.put("report.pdf.crdownload", 50)
        self.assertEqual(self.say(), "I'll tell you when report.pdf is done.")
        self.look()
        p.replace(self.dir / "report.pdf")
        self.look()
        self.assertEqual(self.shown, ["report.pdf is downloaded."])

    def test_a_pause_is_waited_out(self):
        p = self.put("film.mkv.part")
        self.say()
        self.now += 7200                                 # two hours without a byte
        self.assertTrue(self.look(3))
        self.assertEqual(self.shown, [])
        p.rename(self.dir / "film.mkv")
        self.look()
        self.assertEqual(self.shown, ["film.mkv is downloaded."])

    def test_cancelled(self):
        p = self.put("film.mkv.crdownload")
        self.say()
        p.unlink()
        self.assertTrue(self.look())                     # once may be the moment of a rename
        self.assertFalse(self.look())
        self.assertEqual(self.shown, ["The download film.mkv stopped before the end: its file is gone (cancelled or moved)."])

    def test_several_one_by_one(self):
        a, b = self.put("a.zip.crdownload"), self.put("b.zip.crdownload")
        self.assertIn("each of the 2 downloads", self.say())
        a.rename(self.dir / "a.zip")
        self.assertTrue(self.look())
        self.put("c.zip.crdownload")                     # begun later: not asked for
        b.rename(self.dir / "b.zip")
        self.assertFalse(self.look())
        self.assertEqual(self.shown, ["a.zip is downloaded. 1 still running.", "b.zip is downloaded."])

    def test_all_together(self):
        a, b = self.put("a.zip.crdownload"), self.put("b.zip.crdownload")
        self.say("tell me when all downloads are done")
        a.rename(self.dir / "a.zip")
        self.assertTrue(self.look())
        self.assertEqual(self.shown, [])
        b.rename(self.dir / "b.zip")
        self.assertFalse(self.look())
        self.assertEqual(len(self.shown), 1)
        self.assertRegex(self.shown[0], r"^2 downloads are done: [ab]\.zip, [ab]\.zip\.$")

    def test_waits_for_the_end_of_a_game(self):
        p = self.put("a.zip.crdownload")
        self.say()
        p.rename(self.dir / "a.zip")
        self.game = True
        self.assertTrue(self.look(5))
        (self.dir / "a.zip").unlink()                    # he used it meanwhile: it did finish
        self.game = False
        self.look()
        self.assertEqual(self.shown, ["a.zip is downloaded."])

    def test_away_goes_out_at_once_and_stays_up(self):
        p = self.put("a.zip.crdownload")
        self.say()
        p.rename(self.dir / "a.zip")
        self.away = self.game = True
        self.idle = 600.0
        self.look()
        self.assertEqual(self.shown, ["HELD a.zip is downloaded."])

    def test_ends_by_itself(self):
        self.put("a.zip.crdownload")
        self.say()
        self.now += dw.WATCH_S
        self.assertFalse(self.look())
        self.assertIn("not done after 12 hours", self.shown[0])

    def test_folder_gone(self):
        self.put("a.zip.crdownload")
        self.say()
        with mock.patch.object(dw, "folder", lambda: str(self.dir / "nowhere")):
            self.assertTrue(self.look(dw.UNREAD - 1))
            self.assertFalse(self.look())
            self.assertEqual(self.say(), dw.CANT)
        self.assertEqual(len(self.shown), 1)

    def test_stop(self):
        p = self.put("a.zip.crdownload")
        self.say()
        self.assertEqual(self.say("stop watching the download"), "OK, I won't tell you about the download.")
        p.rename(self.dir / "a.zip")
        self.assertFalse(self.look())
        self.assertEqual(self.shown, [])


class Thread(unittest.TestCase):
    def test_runs_only_while_asked(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(dw, "folder", lambda: d), \
                mock.patch.object(dw, "CHECK_S", 0.01), mock.patch.object(dw, "_in_the_way", lambda: False), \
                mock.patch.object(dw, "_show") as show:
            dw.enable({}, hooks=SimpleNamespace())
            self.addCleanup(dw.stop)
            dw.watch()
            self.assertTrue(dw._thread is None or not dw._thread.is_alive())
            p = Path(d, "a.zip.crdownload")
            p.write_bytes(b"x")
            dw.watch()
            self.assertTrue(dw._thread.is_alive())
            p.rename(Path(d, "a.zip"))
            dw._thread.join(5)
            self.assertFalse(dw._thread.is_alive())
            show.assert_called_once_with("a.zip is downloaded.")


if __name__ == "__main__":
    unittest.main()
