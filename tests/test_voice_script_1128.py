"""The four 28 Nov features never tried by voice (audit 2026-12-04): each line of the
2-minute voice script in the wave3 report, through the same decision code Jarvis uses
for a voice or typed command, stopped before anything runs. Fakes only: no window,
screen, Spotify, phone, network or shutdown is touched."""
import types
import unittest
from unittest import mock

from jarvis import apphooks, brain, commands, extras, pccontrol, playlists, quicklane
from jarvis import tg_buttons as tb
from test_tg_buttons import Base, decided

# Made-up playlist names (his real ones are private, in playlists.owner.json).
TEST_LISTS = {"Hindi": (), "Road Trip": ("rode trip", "road trip")}


def setUpModule():
    p = mock.patch.object(playlists, "LISTS", dict(TEST_LISTS))
    p.start()
    unittest.addModuleCleanup(p.stop)


class PrimaryMonitorByVoice(unittest.TestCase):
    """Rule 85. Script lines 1 and 2."""

    def setUp(self):
        pccontrol.enable()
        self.addCleanup(pccontrol.disable)

    def first_module(self, text):
        for mod in extras.MODULES:
            mod = mod if not isinstance(mod, str) else \
                getattr(__import__("jarvis." + mod), mod)
            if getattr(mod, "match", None) and mod.match(text, text):
                return mod
        return None

    def test_script_lines(self):
        for said, screen in (("Make my first monitor my main monitor.", "1"),
                             ("Make my second monitor my main monitor.", "2")):
            with self.subTest(said=said):
                self.assertIsNone(commands.match(said))
                self.assertIs(self.first_module(said), pccontrol)
                self.assertEqual(pccontrol.match(said, said),
                                 ("primary_monitor", {"screen": screen}))

    def test_a_misheard_screen_is_not_switched(self):
        said = "Make my second monitor my main monitor."
        self.assertIsNone(pccontrol.match(said, "make my third monitor my main monitor"))


class PlaylistSongByVoice(unittest.TestCase):
    """Rules 86 and 87. Script lines 3 and 4."""

    def lane(self, said):
        from jarvis import app, habits
        fake = types.SimpleNamespace(_extras_on=lambda: False)
        with mock.patch.object(quicklane, "enabled", return_value=True), \
                mock.patch.object(habits, "enabled", return_value=False):
            return app.Jarvis._habit_lane(fake, said, said, None, {})

    def test_a_named_song_is_decided_with_no_model(self):
        self.assertEqual(self.lane("Play Echo from my liked songs."),
                         ("playlist_song", {"song": "Echo", "list": "Liked Songs"}))
        tool, args = self.lane("Play Kesariya from my Hindi playlist.")
        self.assertEqual((tool, args["song"], args["list"]),
                         ("playlist_song", "Kesariya", "Hindi"))

    def test_song_by_number_goes_to_the_list_not_a_search(self):
        said = "Play the third song from my Hindi playlist."
        # Not a song named "the third song" (decided with no model since 2026-12-25).
        self.assertEqual(self.lane(said), ("pick_song", {"n": 3, "list": "hindi"}))
        # Whatever Claude picks, the after-check makes it song 3 of that list.
        for tool, args in (("spotify_play", {"query": "Hindi", "kind": "playlist"}),
                           ("spotify_resume", {}),
                           ("spotify_play", {"query": "third song", "kind": "track"}),
                           ("playlist_song", {"song": "the third song", "list": "Hindi"})):
            with self.subTest(tool=tool, args=args):
                self.assertEqual(brain.sanity_check(said, tool, args),
                                 ("pick_song", {"n": 3, "list": "hindi"}))
        self.assertEqual(brain.sanity_check("Play the second song on my liked songs.",
                                            "spotify_resume", {}),
                         ("pick_song", {"n": 2, "list": "Liked Songs"}))


class TelegramShutdown(unittest.TestCase):
    """Rule 81. Script lines 5 to 7 (typed in Telegram, not said)."""

    def test_the_words(self):
        self.assertEqual(apphooks.pc_power("Restart my PC"), "restart")
        self.assertEqual(apphooks.pc_power("shut down the computer"), "shutdown")
        self.assertEqual(apphooks.pc_power("cancel shutdown"), "cancel")
        self.assertIsNone(apphooks.pc_power("how do I restart my pc"))
        self.assertIsNone(apphooks.pc_power("shut down"))      # that is Jarvis itself


class TelegramMove(Base):
    """Rule 82. Script line 8: a /move tap does what saying it would."""

    def test_a_tap_is_the_spoken_command(self):
        win = types.SimpleNamespace(app="Spotify", screen=1, minimized=False)
        _, kb = tb.move_panel([win], screens=3)
        b = kb["inline_keyboard"][0][0]
        said = tb.resolve(b["callback_data"])
        self.assertEqual(said, "move Spotify to screen 2")
        self.assertEqual(tuple(decided(said)),
                         ("window", {"action": "move", "app": "Spotify", "monitor": 2}))
        self.assertEqual(tb.resolve(tb.MOVE_DATA), "/move")


class DotsDefault(unittest.TestCase):
    """Rule 83. Script line 9: the pills are on unless [overlay] other_screens = false."""

    def test_on_by_default(self):
        from jarvis.config import DEFAULTS
        self.assertTrue(DEFAULTS["overlay"].get("other_screens", False))


if __name__ == "__main__":
    unittest.main()
