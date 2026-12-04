"""2026-11-18 03:50: "woh Sidemen wala video chala do" with a Sidemen video open in Brave
got "Which Sidemen video?" (rule 13: play the open one). The English hearing was "and
also to play the Sidemen video" and the Hindi line "vo Sidemen vala video chalana"; the
open-tab check read neither form."""
import unittest

from jarvis import brain

CTX = ("Right now: Spotify is open, paused. In front: Brave (YouTube). YouTube videos open "
       "in Brave: 'SIDEMEN MURDER MYSTERY DINNER' (paused).")
WHICH = {"question": "Which Sidemen video? The latest one, or something specific?"}


class VagueVideoTest(unittest.TestCase):
    def test_the_real_hearings_check_the_open_tabs(self):
        out = brain.sanity_check("and also to play the Sidemen video", "ask", dict(WHICH),
                                 CTX, alt="Both admin value vo Sidemen vala video chalana",
                                 second="Both admin value",
                                 roman="vo Sidemen vala video chalana")
        self.assertEqual(out, ("video", {"query": "sidemen", "vague": True}))

    def test_only_the_hindi_line_says_it(self):
        out = brain.sanity_check("Both admin value", "ask", dict(WHICH), CTX,
                                 alt="vo Sidemen vala video chalana",
                                 roman="vo Sidemen vala video chalana")
        self.assertEqual(out[0], "video")

    def test_spellings_and_lead_words(self):
        for said in ("vo sidemen vala video chalana", "wo sidemen wali video chala do",
                     "and also to play the sidemen video", "so play the sidemen video",
                     "Sidemen wala video chala do"):
            m = brain._vague_video(said.lower())
            self.assertIsNotNone(m, said)
            self.assertIn("sidemen", m.group(1))
        for said in ("play the sidemen among us video", "the youtube video was funny",
                     "open the window"):
            self.assertIsNone(brain._vague_video(said), said)

    def test_a_specific_video_still_plays(self):
        self.assertEqual(brain.sanity_check("play the Sidemen among us video", "youtube_play",
                                            {"query": "Sidemen among us"}, CTX),
                         ("youtube_play", {"query": "Sidemen among us"}))

    def test_another_question_is_left_alone(self):
        q = {"question": "What would you like me to search for?"}
        self.assertEqual(brain.sanity_check("Search", "ask", dict(q), CTX,
                                            alt="vo Sidemen vala video chalana"),
                         ("ask", q))


if __name__ == "__main__":
    unittest.main()
