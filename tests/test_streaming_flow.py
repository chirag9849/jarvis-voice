"""play Prime Video / Hotstar: the instant lane resumes a paused player, a title is the small agent's."""
import unittest

from jarvis import streaming_flow as sf


class StreamingLane(unittest.TestCase):
    def test_what_it_takes(self):
        for said, app in (("play prime video", "prime"), ("resume hotstar", "hotstar")):
            hit = sf.match(said)
            self.assertIsNotNone(hit, said)
            self.assertIn(app, str(hit[1]))
        for said in ("play my prime song", "open the door", "delete hotstar"):
            self.assertIsNone(sf.match(said), said)


if __name__ == "__main__":
    unittest.main()
