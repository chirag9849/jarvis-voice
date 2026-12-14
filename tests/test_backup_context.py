"""The backup brain's context must hold the real prompt (13 Dec 2026: 8,305 tokens
overflowed 8192 and both brains failed)."""
import unittest

from jarvis import config, brain


class BackupContextTest(unittest.TestCase):
    def test_default_holds_the_prompt_seen_on_13_dec(self):
        llm = config.DEFAULTS["llm"]
        self.assertGreaterEqual(brain.backup_config(llm)["context"], 8305 + 1024)


if __name__ == "__main__":
    unittest.main()
