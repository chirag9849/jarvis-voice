"""The longest a spoken answer may take counts from its first word, not from when Jarvis
began to wait (2026-12-21): a "yes" or "allowed, allowed" said late in the 15 to 20 s window
was cut off after its first word."""
import unittest

from test_scribe_live import ListenerBase, block


class AnswerWindowTest(ListenerBase):
    def start(self, waited, follow=True):
        lis = self.make()
        lis.stt = {"no_speech_timeout": 5, "answer_timeout": 20, "max_command": 2}
        self.wake()
        lis._follow = follow
        self.speak(loud=2)
        lis._t0 -= waited                        # he thought it over first
        return lis

    def test_a_late_answer_is_heard_to_its_end(self):
        lis = self.start(16)
        lis._step(block(0.3), self.app)
        self.assertEqual(lis.state, "listening")
        self.end()
        self.assertEqual(len(self.handled), 1)

    def test_an_endless_answer_still_ends(self):
        lis = self.start(16)
        for _ in range(60):                      # 60 blocks of 80 ms: over 2 s
            if lis.state != "listening":
                break
            lis._step(block(0.3), self.app)
        self.assertNotEqual(lis.state, "listening")
        lis._finisher.join(5)

    def test_a_command_after_the_wake_word_is_as_before(self):
        lis = self.start(16, follow=False)
        lis._step(block(0.3), self.app)
        self.assertNotEqual(lis.state, "listening")
        lis._finisher.join(5)


if __name__ == "__main__":
    unittest.main()
