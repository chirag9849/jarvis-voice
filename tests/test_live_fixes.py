"""Fixes from the owner's first live run on the Lenovo webcam mic (2026-11-17):
video voices opening the box, "play Tum Hi Ho" silently dropped, "play Sideman
video" not asking which one, and a switched-to YouTube tab staying paused."""
import ctypes
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import browser
from jarvis.brain import sanity_check
from jarvis.pcaudio import OutputMeter
from jarvis.voiceid import VoiceID


def voice(threshold=0.632, wake_floor=0.42):
    v = VoiceID.__new__(VoiceID)
    v.cfg = {"enabled": True, "strong_wake": 0.75, "floor_while_playing": 0.6}
    v.wake_ref = v.cmd_ref = object()                 # "enrolled"
    v.threshold, v.wake_floor = threshold, wake_floor
    return v


class VoiceCheckTest(unittest.TestCase):
    def test_video_voices_blocked_only_while_the_pc_plays_sound(self):
        v = voice()
        for video_voice in (0.55, 0.57):                 # the three live false triggers
            self.assertFalse(v.wake_is_plausible(video_voice, pc_playing=True))
        for owner in (0.63, 0.79, 0.84):                 # the owner's wakes that day
            self.assertTrue(v.wake_is_plausible(owner, pc_playing=True))
        self.assertTrue(v.wake_is_plausible(0.55, pc_playing=False))

    def test_strong_wake_is_enough(self):
        v = voice()
        ok, fused = v.accept(0.84, 1.0, 0.11, 2.0)       # "Plato Nigo": fused 0.58, rejected
        self.assertTrue(ok)
        self.assertLess(fused, v.threshold)
        ok, _ = v.accept(0.55, 1.0, 0.15, 2.0)            # video voice: still rejected
        self.assertFalse(ok)

    def test_probably_owner(self):
        v = voice()
        self.assertTrue(v.probably_owner(0.63))
        self.assertFalse(v.probably_owner(0.55))


class AskWhichVideoTest(unittest.TestCase):
    """A channel with no video named becomes a vague "video" request: an open matching
    tab is played, otherwise Jarvis asks which one."""

    def ask(self, text):
        tool, args = sanity_check(text, "youtube_play", {"query": "x", "newest": True})
        return "vague" if tool == "video" and args.get("vague") else tool

    def test_channel_without_a_video_is_vague(self):
        for text in ("Play Sideman video.", "play a sidemen video", "watch mr beast video",
                     "Hey Jarvis, play Sidemen videos on YouTube"):
            self.assertEqual(self.ask(text), "vague", text)

    def test_specific_or_latest_plays(self):
        for text in ("play the latest sidemen video", "play new sidemen video",
                     "play the Sidemen among us video", "play sidemen"):
            self.assertEqual(self.ask(text), "youtube_play", text)

    def test_model_slips_seen_live(self):
        tool, args = sanity_check("play the sideman video that I was just watching.",
                                  "next_episode", {})
        self.assertEqual((tool, args["query"]), ("video", "sideman"))
        tool, args = sanity_check("Open Brave and play the sideman video.", "open_app",
                                  {"name": "Brave"})
        self.assertEqual((tool, args["query"]), ("video", "sideman"))
        self.assertEqual(sanity_check("open brave", "open_app", {"name": "Brave"})[0], "open_app")
        tool, args = sanity_check("play the sideman video that I was just watching",
                                  "youtube_play", {"query": "SIDEMEN MAFIA | IMPRACTICAL JOKERS"})
        self.assertEqual((tool, args["query"]), ("video", "sideman"))
        self.assertEqual(sanity_check("play the next episode", "next_episode", {})[0],
                         "next_episode")


class GeneralRulesTest(unittest.TestCase):
    """Design note: fix the general problem, not single phrases. A search must name
    something; if the model says it can't do something Jarvis does, ask which one."""

    def test_searches_that_name_nothing(self):
        cases = [
            ("Play Sportify.", "spotify_play", {"query": "Sportify", "kind": "artist"},
             "spotify_resume"),
            ("play music", "spotify_play", {"query": "Spotify Music", "kind": "playlist"},
             "spotify_resume"),
            ("play the music", "spotify_play", {"query": "music", "kind": "track"},
             "spotify_resume"),
            ("play the video", "youtube_play", {"query": "video"}, "video"),
            ("search it up", "web_search", {"query": "it up"}, "ask"),
            # 2026-11-24: no "What should I put on Netflix?" (his answers went nowhere):
            # "put on" plays what's open (the flow asks there), "open" just opens it.
            ("put on netflix", "netflix_open", {"title": "Netflix"}, "media"),
            ("open netflix on third monitor", "netflix_open", {"title": "Netflix",
                                                               "monitor": 3}, "open_app"),
            ("open spotify and play", "open_app", {"name": "Spotify"}, "spotify_resume"),
        ]
        for text, tool, args, want in cases:
            self.assertEqual(sanity_check(text, tool, dict(args))[0], want, text)
        _, a = sanity_check("play the video", "youtube_play", {"query": "video"})
        self.assertEqual(a["query"], "")

    def test_named_things_still_search(self):
        for text, tool, args in [
            ("play arijit", "spotify_play", {"query": "Arijit Singh", "kind": "artist"}),
            ("play kesariya", "spotify_play", {"query": "Kesariya", "kind": "track"}),
            ("search ipl auction", "web_search", {"query": "ipl auction"}),
            ("watch dark on netflix", "netflix_open", {"title": "Dark"}),
            ("open spotify", "open_app", {"name": "Spotify"}),
        ]:
            self.assertEqual(sanity_check(text, tool, dict(args))[0], tool, text)

    def test_cant_becomes_ask_when_jarvis_can(self):
        self.assertEqual(sanity_check("wifi is so slow, switch it", "answer",
                                      {"text": "I can't switch your Wi-Fi."}),
                         ("wifi_connect", {"network": "?"}))
        self.assertEqual(sanity_check("sound on the monitor please", "answer",
                                      {"text": "I can't control that."})[0], "audio_output")
        for text in ("shut down my laptop", "delete that video", "send hi to rohan"):
            self.assertEqual(sanity_check(text, "answer", {"text": "I can't do that."})[0],
                             "answer", text)


class VideoTabsTest(unittest.TestCase):
    """tools._video: an open matching YouTube tab wins; several and none on screen ->
    ask which; nothing open -> ask (vague) or search YouTube."""

    def plan(self, hits, **kw):
        from jarvis.tools import Tools
        t = Tools.__new__(Tools)
        t._youtube_search_play = lambda q, n=False: ("search", q, n)
        with mock.patch("jarvis.browser.video_tabs", return_value=hits):
            return t._video(**kw)

    def tab(self, title, selected=False, z=0):
        return {"title": title, "selected": selected, "z": z, "win": None, "tab": None}

    def test_one_open_match_is_played(self):
        p = self.plan([self.tab("SIDEMEN MAFIA IS BACK")], query="sideman", vague=True)
        self.assertIn("SIDEMEN MAFIA IS BACK", p.label)
        self.assertIsNone(p.ask)

    def test_the_tab_on_screen_wins(self):
        p = self.plan([self.tab("SIDEMEN MAFIA IS BACK"),
                       self.tab("SIDEMEN FIRST TO ESCAPE THE MANSION", selected=True)],
                      query="sidemen")
        self.assertIn("MANSION", p.label)

    def test_several_and_none_on_screen_asks_which(self):
        p = self.plan([self.tab("SIDEMEN MAFIA IS BACK"),
                       self.tab("SIDEMEN FIRST TO ESCAPE THE MANSION")], query="sidemen")
        self.assertIn("MAFIA", p.ask)
        self.assertIn("MANSION", p.ask)

    def test_nothing_open(self):
        self.assertIn("Which sidemen video", self.plan([], query="sidemen", vague=True).ask)
        self.assertEqual(self.plan([], query="avengers trailer"), ("search", "avengers trailer",
                                                                  False))


class ModelModeAndStopWordTest(unittest.TestCase):
    def test_model_mode_keeps_only_safety_rules(self):
        from jarvis.commands import match
        self.assertIsNone(match("pause the video", "model"))
        self.assertIsNone(match("open whatsapp", "model"))
        self.assertEqual(match("shut down", "model")[0], "jarvis_shutdown")
        self.assertEqual(match("shut down my laptop", "model")[0], "answer")
        self.assertEqual(match("pause the video", "rules")[0], "media")

    def test_stop_word(self):
        from jarvis.commands import says_stop
        for text in ("terminate", "Terminate.", "play sidemen terminated", "terminator"):
            self.assertTrue(says_stop(text), text)
        for text in ("determine the score", "play the term paper video", "open terminal"):
            self.assertFalse(says_stop(text), text)


class WhilePlayingTest(unittest.TestCase):
    """Owner's rule (2026-11-17): while the PC plays sound, only pause / stop and
    shut down work, and the box stays hidden while listening."""

    def test_only_pause_and_shutdown(self):
        from jarvis.commands import allowed_while_playing as ok
        for text in ("pause the video", "Pause the music.", "pause", "pause it",
                     "stop the music", "Hey Jarvis, pause the video", "pause spotify",
                     "shut down", "turn yourself off"):
            self.assertIsNotNone(ok(text), text)
        for text in ("play", "resume", "play the next video", "volume down", "open whatsapp",
                     "I didn't kill it", "play tum hi ho", "next song"):
            self.assertIsNone(ok(text), text)

    def test_box_stays_hidden_while_listening(self):
        from jarvis import listener
        lis = listener.Listener.__new__(listener.Listener)
        lis.overlay = mock.Mock()
        lis.online, lis.vad = mock.Mock(), mock.Mock()
        lis._app = None
        lis._begin(0.7, 1.0, pause_only=True)
        lis.overlay.listening.assert_not_called()
        lis._begin(0.7, 1.0)
        lis.overlay.listening.assert_called_once()


class OutputMeterTest(unittest.TestCase):
    def run_meter(self, peak):
        m = OutputMeter(window_s=0.3, poll_s=0.02)
        m._read_meters = lambda: [SimpleNamespace(GetPeakValue=lambda: peak)]
        # None of his real audio sessions (review 2026-11-18: the first real read could
        # outlast a fixed 0.2 s sleep), and a wait for samples instead of a fixed sleep.
        m._read_capture_sessions = m._read_media_sessions = lambda: []
        m.start()
        try:
            end = time.monotonic() + 5.0
            while len(m._recent) < 3 and time.monotonic() < end:
                time.sleep(0.01)
            return m.playing()
        finally:
            m.stop()

    def test_sound_and_silence(self):
        self.assertTrue(self.run_meter(0.4))
        self.assertFalse(self.run_meter(0.0))


class PlayIfPausedTest(unittest.TestCase):
    def run_it(self, sound, front=True, tab_name="SIDEMEN MAFIA IS BACK - YouTube",
               session=None):
        win, tab = SimpleNamespace(NativeWindowHandle=42), SimpleNamespace(Name=tab_name)
        u = ctypes.windll.user32
        from jarvis import control, media
        self.fake = SimpleNamespace(acted=[], act=lambda c, s: self.fake.acted.append(c) or True)
        # Never the owner's real media sessions or windows.
        with mock.patch.object(browser, "_brave_sound", return_value=sound), \
                mock.patch.object(browser, "_youtube_session", return_value=session), \
                mock.patch.object(media, "shared", return_value=self.fake), \
                mock.patch.object(control, "_focus_page"), \
                mock.patch.object(browser.time, "sleep"), \
                mock.patch.object(u, "GetForegroundWindow", return_value=42 if front else 7), \
                mock.patch.object(u, "keybd_event") as key:
            browser._play_if_paused(win, tab)
        return key.call_count

    def test_media_session_decides_when_there_is_one(self):
        # A muted / quiet video looked paused, and "k" paused it (review 2026-11-17).
        from jarvis.media import Session
        on = Session("Brave", "Playing", "SIDEMEN MAFIA IS BACK")
        self.assertEqual(self.run_it(sound=0.0, session=on), 0)
        self.assertEqual(self.fake.acted, [])
        off = Session("Brave", "Paused", "SIDEMEN MAFIA IS BACK")
        self.assertEqual(self.run_it(sound=0.0, session=off), 0)
        self.assertEqual(self.fake.acted, ["play"])

    def test_paused_video_gets_play(self):
        self.assertEqual(self.run_it(sound=0.0), 2)        # key down + up

    def test_playing_video_left_alone(self):
        self.assertEqual(self.run_it(sound=0.4), 0)
        self.assertEqual(self.run_it(sound=0.0, tab_name="X - YouTube - Audio playing"), 0)

    def test_no_key_when_brave_not_in_front(self):
        self.assertEqual(self.run_it(sound=0.0, front=False), 0)


if __name__ == "__main__":
    unittest.main()
