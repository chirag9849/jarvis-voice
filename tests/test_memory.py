import tempfile
import unittest
from pathlib import Path

from jarvis.memory import Memory


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "memory.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_everything_survives_a_restart(self):
        m = Memory(self.path)
        m.remember("contacts", "9876543210", "Mom")
        m.remember("places", r"E:\Study\Thesis", "thesis folder")
        m.remember("facts", "my favourite show is Succession")
        m.note("play tum hi ho", "Spotify · tum hi ho")
        m.set_last_video(r"F:\TV\Show.S01E01.mkv")

        again = Memory(self.path)                 # as if Jarvis restarted
        self.assertEqual(again.contact("mom's"), "9876543210")
        self.assertEqual(again.place("my thesis folder"), r"E:\Study\Thesis")
        self.assertIn("my favourite show is Succession", again.data["facts"])
        self.assertEqual(again.recent[-1]["heard"], "play tum hi ho")
        self.assertEqual(again.data["last_video"], r"F:\TV\Show.S01E01.mkv")
        prompt = again.as_prompt()
        for bit in ("Succession", "Mom", "thesis folder", "play tum hi ho", "Show.S01E01.mkv"):
            self.assertIn(bit, prompt)

    def test_recent_keeps_last_ten(self):
        m = Memory(self.path)
        for i in range(15):
            m.note(f"cmd {i}", "did")
        self.assertEqual([r["heard"] for r in Memory(self.path).recent][0], "cmd 5")


if __name__ == "__main__":
    unittest.main()
