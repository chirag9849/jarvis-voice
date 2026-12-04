"""Run with:  python -m unittest discover -s tests -v"""
import unittest

from jarvis.commands import match, normalize
from jarvis.tools import ToolError, validate


class Commands(unittest.TestCase):
    def check(self, said, tool, args=None):
        got = match(said)
        self.assertIsNotNone(got, f"no match for {said!r}")
        self.assertEqual(got[0], tool, said)
        if args is not None:
            self.assertEqual(got[1], args, said)

    def test_normalize(self):
        self.assertEqual(normalize("Hey Jarvis, play Kesariya on Spotify please."),
                         "play kesariya on spotify")
        self.assertEqual(normalize("A Jarvis play Lofi hip hop on YouTube"),
                         "play lofi hip hop on youtube")
        self.assertEqual(normalize("Hey Jarvis! Set volume to 30."), "set volume to 30")
        # "a" is only stripped when Jarvis follows it
        self.assertEqual(normalize("a song please"), "a song")

    def test_shutdown(self):
        for said in ["Hey Jarvis, shut down.", "shutdown", "Jarvis turn yourself off",
                     "turn off", "stop listening", "go offline", "Goodbye Jarvis"]:
            self.check(said, "jarvis_shutdown", {})

    def test_shutdown_never_matches_pc_requests(self):
        for said in ["shut down the computer", "turn off the pc", "Hey Jarvis, shut down my laptop",
                     "restart the system", "please reboot windows now"]:
            got = match(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got[0], "answer", said)
            self.assertIn("can't", got[1]["text"])

    def test_bye_alone_doesnt_turn_jarvis_off(self):
        # "okay bye" on a call, Whisper's made-up "Bye.", "exit" meaning full screen.
        for said in ["bye", "Okay, bye.", "goodbye", "exit", "quit", "Hey Jarvis, exit"]:
            got = match(said, "model")
            self.assertTrue(got is None or got[0] != "jarvis_shutdown", said)
        for said in ["bye Jarvis", "quit jarvis", "exit Jarvis"]:
            self.check(said, "jarvis_shutdown", {})

    def test_media(self):
        # Pause and play are never a toggle (a toggle could start what it meant to stop).
        self.check("pause", "media", {"action": "pause"})
        self.check("Pause the video.", "media", {"action": "pause"})
        self.check("stop the music", "media", {"action": "pause"})
        self.check("resume", "media", {"action": "play"})
        self.check("play it", "media", {"action": "play"})
        self.check("next song", "media", {"action": "next"})
        self.check("skip this", "media", {"action": "next"})
        self.check("previous track", "media", {"action": "previous"})
        self.check("mute", "media", {"action": "mute"})

    def test_volume(self):
        self.check("volume up", "volume", {"direction": "up"})
        self.check("turn it down", "volume", {"direction": "down"})
        self.check("set volume to 30", "volume", {"direction": "set", "level": 30})
        self.check("volume 70%", "volume", {"direction": "set", "level": 70})

    def test_youtube(self):
        self.check("Play lofi hip hop on YouTube.", "youtube_play", {"query": "lofi hip hop"})
        self.check("search cricket highlights on youtube", "youtube_search",
                   {"query": "cricket highlights"})
        self.check("search youtube for mkbhd iphone review", "youtube_search",
                   {"query": "mkbhd iphone review"})

    def test_spotify_netflix(self):
        self.check("play Kesariya on Spotify", "spotify_play",
                   {"query": "kesariya", "kind": "track"})
        self.check("Watch Stranger Things on Netflix", "netflix_open",
                   {"title": "stranger things"})

    def test_whatsapp(self):
        self.check("open whatsapp", "whatsapp_open", {})
        self.check("open chat with mom", "whatsapp_open", {"contact": "mom"})
        self.check("open Rohan's chat", "whatsapp_open", {"contact": "rohan"})

    def test_reading_messages_just_opens_the_chat(self):
        self.check("read my messages from mom", "whatsapp_open", {"contact": "mom"})
        self.check("check Rohan's messages", "whatsapp_open", {"contact": "rohan"})
        self.check("Hey Jarvis, read my WhatsApp messages", "whatsapp_open", {})
        self.check("check my messages", "whatsapp_open", {})
        self.check("did priya reply", "whatsapp_open", {"contact": "priya"})

    def test_next_episode(self):
        for said in ["next episode", "play the next episode", "aage ka episode chalao"]:
            self.check(said, "next_episode", {})

    def test_remember_number(self):
        self.check("Remember Mom's number is 98765 43210", "remember",
                   {"text": "9876543210", "kind": "contact", "name": "mom"})
        self.check("remember that my brother's whatsapp number is +91 98111 22233", "remember",
                   {"text": "+919811122233", "kind": "contact", "name": "brother"})

    def test_search_and_memory(self):
        self.check("google weather in mumbai", "web_search", {"query": "weather in mumbai"})
        self.check("search for best biryani near me", "web_search",
                   {"query": "best biryani near me"})
        # general "remember ..." goes to the model, which files it properly
        self.assertIsNone(match("remember that my movies are on the F drive"))

    def test_falls_through_to_model(self):
        for said in ["what's the time", "open my thesis folder and play the latest video",
                     "can you find that interstellar video I downloaded"]:
            self.assertIsNone(match(said), said)


class ModelSanity(unittest.TestCase):
    def test_contact_not_said_is_dropped(self):
        from jarvis.brain import sanity_check
        self.assertEqual(sanity_check("read me my latest messages", "whatsapp_open",
                                      {"contact": "Mom"}), ("whatsapp_open", {}))
        self.assertEqual(sanity_check("check what rohan sent", "whatsapp_open",
                                      {"contact": "Rohan"}), ("whatsapp_open", {"contact": "Rohan"}))

    def test_channel_without_video_asks(self):
        from jarvis.brain import sanity_check
        tool, args = sanity_check("play a sidemen video", "youtube_play",
                                  {"query": "Sidemen", "newest": True})
        # Vague: checks the open Brave tabs first, then asks which one (tools._video).
        self.assertEqual((tool, args["vague"]), ("video", True))
        self.assertIn("sidemen", args["query"].lower())
        self.assertEqual(sanity_check("play the latest sidemen video", "youtube_play",
                                      {"query": "Sidemen", "newest": True})[0], "youtube_play")

    def test_skip_means_next(self):
        from jarvis.brain import sanity_check
        self.assertEqual(sanity_check("skip this song", "media", {"action": "previous"}),
                         ("media", {"action": "next"}))


class Validation(unittest.TestCase):
    def test_unknown_tool_rejected(self):
        with self.assertRaises(ToolError):
            validate("delete_file", {"path": "C:\\"})

    def test_enum_enforced(self):
        with self.assertRaises(ToolError):
            validate("media", {"action": "shutdown_pc"})

    def test_volume_clamped(self):
        self.assertEqual(validate("volume", {"direction": "set", "level": 400})["level"], 100)

    def test_required(self):
        with self.assertRaises(ToolError):
            validate("youtube_play", {})


if __name__ == "__main__":
    unittest.main()
