"""Parts of his words Claude's actions leave out (brain.missing_parts, design note
12:55: "when I give Jarvis tasks that have multiple steps, it almost always doesn't do
the second part"; 12:48 "Play Netflix on the third monitor" -> media play only).

Pure functions and a fake Claude response list: no windows, no network, no data/."""
import unittest

from jarvis import cloud_brain
from jarvis.brain import missing_parts


def M(text, steps, alt=None):
    return missing_parts(text, steps, None, alt)


class ScreenTest(unittest.TestCase):
    def test_the_1248_command(self):
        self.assertEqual(M("Play Netflix on the third monitor.",
                           [("media", {"action": "play", "app": "netflix"})]),
                         [("media", {"action": "play", "app": "netflix"}),
                          ("window", {"action": "move", "app": "netflix", "monitor": 3})])

    def test_other_shows(self):
        got = M("play lofi on Spotify on screen two", [("spotify_play", {"query": "lofi"})])
        self.assertEqual(got[-1], ("window", {"action": "move", "app": "spotify",
                                              "monitor": 2}))
        got = M("open my downloads folder on the first monitor",
                [("open_place", {"query": "Downloads", "kind": "folder"})])
        self.assertEqual(got[-1], ("window", {"action": "move", "app": "", "monitor": 1}))

    def test_already_there_or_not_a_destination(self):
        for text, steps in (
                ("open Claude on the third monitor", [("open_app", {"name": "Claude",
                                                                    "monitor": 3})]),
                ("move Brave to screen 1", [("window", {"action": "move", "app": "Brave",
                                                        "monitor": 1})]),
                ("pause the video on my second monitor", [("media", {"action": "pause"})]),
                ("what's on my second screen", [("answer", {"text": "x"})]),
                ("play Netflix", [("media", {"action": "play", "app": "netflix"})])):
            with self.subTest(text=text):
                self.assertEqual(M(text, steps), steps)

    def test_both_hearings_must_name_the_screen(self):
        steps = [("media", {"action": "play", "app": "netflix"})]
        self.assertEqual(M("Play Netflix on the third monitor.", steps,
                           alt="Play Netflix on the first monitor."), steps)
        self.assertEqual(len(M("Play Netflix on the third monitor.", steps,
                               alt="play netflix on the third monitor")), 2)

    def test_before_a_question(self):
        got = M("play Netflix on the second screen and what's the weather",
                [("media", {"action": "play", "app": "netflix"}),
                 ("ask", {"question": "Which city?"})])
        self.assertEqual([t for t, _ in got], ["media", "window", "ask"])


class FullScreenTest(unittest.TestCase):
    def test_after_a_move(self):
        self.assertEqual(M("Shift my Spotify to third monitor in full screen.",
                           [("window", {"action": "move", "app": "Spotify", "monitor": 3})]),
                         [("window", {"action": "move", "app": "Spotify", "monitor": 3}),
                          ("window", {"action": "maximize", "app": "spotify"})])
        got = M("Shift the VLC player to the third screen and full screen",
                [("window", {"action": "move", "app": "VLC", "monitor": 3})])
        self.assertEqual(got[-1], ("app_control", {"app": "video player",
                                                   "action": "full_screen"}))

    def test_after_a_play(self):
        got = M("play the video in full screen", [("media", {"action": "play",
                                                             "app": "youtube"})])
        self.assertEqual(got[-1], ("app_control", {"app": "youtube", "action": "full_screen"}))

    def test_not_when_leaving_or_already_there(self):
        for text, steps in (
                ("exit full screen and play the next video",
                 [("app_control", {"app": "youtube", "action": "exit_full_screen"})]),
                ("full screen the video", [("app_control", {"app": "youtube",
                                                            "action": "full_screen"})]),
                ("play it but not in full screen", [("media", {"action": "play",
                                                               "app": "youtube"})])):
            with self.subTest(text=text):
                self.assertEqual(M(text, steps), steps)


class WiredTest(unittest.TestCase):
    def test_combine_steps_adds_it(self):
        got = cloud_brain.combine_steps(
            "Play Netflix on the third monitor.",
            [{"tool": "media", "args": {"action": "play", "app": "netflix"}}],
            None, None, False)
        self.assertEqual(got[0], "steps")
        self.assertEqual([s["tool"] for s in got[1]["steps"]], ["media", "window"])
        self.assertEqual(got[1]["steps"][1]["args"]["monitor"], 3)


if __name__ == "__main__":
    unittest.main()


class WrongSiteTest(unittest.TestCase):
    def test_netflix_tools_when_he_named_prime(self):
        from jarvis.brain import wrong_site
        self.assertEqual(wrong_site("play Mockingjay Part 1 on Prime Video",
                                    [("netflix_open", {"title": "Mockingjay Part 1"})]),
                         [("streaming", {"site": "prime", "op": "play",
                                         "title": "Mockingjay Part 1"})])
        self.assertEqual(wrong_site("pause Hotstar", [("media", {"action": "pause",
                                                                 "app": "netflix"})]),
                         [("media", {"action": "pause", "app": "hotstar"})])

    def test_left_alone(self):
        from jarvis.brain import wrong_site
        for text in ("play Breaking Bad on Netflix",
                     "play Mockingjay on Netflix, not Prime Video",
                     "play Mockingjay"):
            steps = [("netflix_open", {"title": "Mockingjay"})]
            self.assertEqual(wrong_site(text, steps), steps, text)


class ReviewFixesTest(unittest.TestCase):
    """The 2026-11-22 review of missing_parts / wrong_site."""

    def test_the_site_goes_first_and_rewrites_moves_and_full_screen(self):
        got = cloud_brain.combine_steps(
            "play Panchayat on Hotstar on my second monitor",
            [{"tool": "netflix_open", "args": {"title": "Panchayat"}}], None, None, False)
        self.assertEqual([(s["tool"], s["args"].get("app") or s["args"].get("site"))
                          for s in got[1]["steps"]], [("streaming", "hotstar"),
                                                      ("window", "hotstar")])
        from jarvis.brain import wrong_site
        self.assertEqual(wrong_site("play Mockingjay on Prime Video in full screen",
                                    [("app_control", {"app": "netflix",
                                                      "action": "full_screen"}),
                                     ("window", {"action": "move", "app": "netflix",
                                                 "monitor": 2})]),
                         [("app_control", {"app": "prime", "action": "full_screen"}),
                          ("window", {"action": "move", "app": "prime", "monitor": 2})])

    def test_dont_make_it_full_screen(self):
        steps = [("netflix_open", {"title": "Dark"})]
        for text in ("play Dark on Netflix but don't make it full screen",
                     "play Dark on Netflix, never go full screen",
                     "play Dark on Netflix and do not go full screen"):
            self.assertEqual(M(text, steps), steps, text)
        # Leaving it in one piece and asking in another: the asking piece counts.
        got = M("exit full screen and play Dark on Netflix in full screen",
                [("app_control", {"app": "youtube", "action": "exit_full_screen"}),
                 ("netflix_open", {"title": "Dark"})])
        self.assertEqual(got[-1], ("app_control", {"app": "netflix", "action": "full_screen"}))

    def test_the_screen_goes_with_its_own_action(self):
        got = M("play Dark on Netflix on the second screen and pause Spotify",
                [("netflix_open", {"title": "Dark"}),
                 ("media", {"action": "pause", "app": "spotify"})])
        self.assertEqual(got, [("netflix_open", {"title": "Dark"}),
                               ("window", {"action": "move", "app": "netflix", "monitor": 2}),
                               ("media", {"action": "pause", "app": "spotify"})])
        got = M("play lofi on Spotify and Dark on Netflix on monitor 2",
                [("spotify_play", {"query": "lofi"}), ("netflix_open", {"title": "Dark"})])
        self.assertEqual(got[-1], ("window", {"action": "move", "app": "netflix",
                                              "monitor": 2}))

    def test_not_a_screen_here(self):
        for text, steps in (
                ("open YouTube and set the screen to dark mode",
                 [("open_url", {"url": "https://youtube.com"})]),
                ("play lofi on YouTube and the projector off",
                 [("youtube_play", {"query": "lofi"})]),
                ("play it on my second monitor", [("media", {"action": "play"})]),
                ("pause Netflix and make Spotify full screen",
                 [("media", {"action": "pause", "app": "netflix"})])):
            self.assertEqual(M(text, steps), steps, text)
        from jarvis.brain import screen_number
        self.assertEqual(screen_number("move it to monitor to"), 2)          # unchanged
        self.assertIsNone(screen_number("set the screen to dark mode", strict=True))
        self.assertEqual(screen_number("play it on the projector", strict=True), 3)

    def test_a_full_screen_needs_an_action_that_shows_something(self):
        got = M("pause Spotify and play Dark on Netflix in full screen",
                [("media", {"action": "pause", "app": "spotify"}),
                 ("netflix_open", {"title": "Dark"})])
        self.assertEqual(got[-1], ("app_control", {"app": "netflix", "action": "full_screen"}))
