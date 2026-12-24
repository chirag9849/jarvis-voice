import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_without_control_mode_a_code_is_remembered_as_ever(self):
        m = Memory(self.path)
        self.assertEqual(m.remember("facts", "the gate code is 739204"), "Got it, I'll remember that")
        self.assertEqual(m.remember("contacts", "739204", "locker code"), "Saved locker code")
        self.assertTrue(m.learn_rule("when I say gate, tell me the gate code is 739204"))
        self.assertIn("the gate code is 739204", Memory(self.path).data["facts"])
        self.assertIn("the gate code is 739204", m.as_prompt())

    @mock.patch("jarvis.passwords.CONTROL_ON", True)
    def test_a_code_he_says_in_control_mode_is_never_in_the_file(self):
        from jarvis.memory import NOT_KEPT
        m = Memory(self.path)
        for kind, text, name in (("facts", "the gate code is 739204", None), ("facts", "739204", "locker code"),
                                 ("contacts", "4111 1111 1111 1111", "my card"), ("facts", "the wifi password is mangotree9", None)):
            self.assertEqual(m.remember(kind, text, name), NOT_KEPT, text)
        self.assertEqual(m.learn_rule("when I say gate, tell me the gate code is 739204"), "")
        m.note("remember the gate code is 739204", "Saved 739204")
        raw = self.path.read_text(encoding="utf-8")
        for secret in ("739204", "4111", "mangotree"):
            self.assertNotIn(secret, raw)
        self.assertIn("remember the gate code is [", raw)

    @mock.patch("jarvis.passwords.CONTROL_ON", True)
    def test_his_other_numbers_are_kept_to_the_letter(self):
        m = Memory(self.path)
        for fact in ("my flat is 1204 in Wing B", "the pin code of Pune is 411001", "my car is MH12AB4821",
                     "the dress code on Friday is black", "my locker is number 482"):
            self.assertNotIn("don't", m.remember("facts", fact), fact)
            self.assertIn(fact, m.data["facts"])
        self.assertEqual(m.remember("places", r"E:\\Work\\Code 4821", "code folder"), "Saved code folder")
        self.assertTrue(m.learn_rule("when I say usual volume, set it to 35"))
        m.note("play song 1942 at volume 30", "Spotify 30%")
        self.assertEqual(m.recent[-1]["heard"], "play song 1942 at volume 30")


if __name__ == "__main__":
    unittest.main()
