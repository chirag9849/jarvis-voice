"""Design note: "open Spotify and play the third song on the list" pressed play on
whatever was there. Now pick_song plays the Nth row of the song list showing, by the
row's own Play button, and the eyes look at once when there is no list. Fake Spotify
tree, fake media sessions: never the real Spotify."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, playlists, spotify

# Made-up lists known by name (as in test_playlist_song), never the files' own lists.
TEST_LISTS = {"Meetha Paani": (), "Hindi": (),
              "Your All-Time Top Songs": ("all time top", "all time top songs"),
              "My Shazam Tracks": ("shazam",)}


def setUpModule():
    p = mock.patch.object(playlists, "LISTS", dict(TEST_LISTS))
    p.start()
    unittest.addModuleCleanup(p.stop)
    # The real window was found when Spotify was open (2026-12-25); also for `discover -s tests`.
    w = mock.patch.object(spotify, "_spotify_window", return_value=None)
    w.start()
    unittest.addModuleCleanup(w.stop)


class Ctrl:
    def __init__(self, kind, name="", kids=()):
        self.ControlTypeName, self.Name, self._kids = kind, name, list(kids)
        self.invoked = 0

    def GetChildren(self):
        return list(self._kids)

    def GetInvokePattern(self):
        return SimpleNamespace(Invoke=lambda: setattr(self, "invoked", self.invoked + 1))


def song_row(pos, title, playing=False):
    button = Ctrl("ButtonControl", ("Pause " if playing else "Play ") + title)
    label = f"{pos} {title}" if pos else title
    return Ctrl("DataItemControl", label, [
        Ctrl("GroupControl", title, [Ctrl("DataItemControl", "", [button]),
                                     Ctrl("DataItemControl", title)])]), button


def window(page, rows, grid_name=None):
    grid = Ctrl("DataGridControl", grid_name or page,
                [Ctrl("HeaderControl", "header")] + rows)
    library = Ctrl("DataGridControl", "Your Library", [song_row(1, "Hindi")[0]])
    doc = Ctrl("DocumentControl", f"Spotify - {page}", [grid])
    return Ctrl("WindowControl", "Spotify Premium", [library, doc])


class ScrollView:
    """A fake virtualized song list: only the rows in view exist (as Spotify draws
    ~30-50 at a time), and the view scrolls by ScrollPattern percent."""

    def __init__(self, songs, shown=20, start_pct=0.0, readable=True):
        self.songs = songs                      # [(pos, title)], the whole list in order
        self.shown, self.pct, self.readable = shown, start_pct, readable
        self.buttons = {}
        self.grid = Ctrl("DataGridControl", "Hindi")
        self.grid.GetChildren = self.drawn
        self.grid.GetParentControl = lambda: self
        self.VerticallyScrollable = True
        self.VerticalViewSize = 100.0 * shown / max(1, len(songs))
        self.scrolls = []

    # the view's own pattern
    def GetPattern(self, _id):
        return self if self.readable else None

    def GetParentControl(self):
        return None

    @property
    def VerticalScrollPercent(self):
        return self.pct

    def SetScrollPercent(self, _h, v):
        self.scrolls.append(v)
        self.pct = v

    def drawn(self):
        first = int(round((len(self.songs) - self.shown) * self.pct / 100.0))
        first = max(0, min(first, len(self.songs) - self.shown))
        out = [Ctrl("HeaderControl", "header"),
               Ctrl("DataItemControl", "# Title Album Date added")]
        for pos, title in self.songs[first:first + self.shown]:
            row, button = song_row(pos, title)
            self.buttons.setdefault(title, []).append(button)
            out.append(row)
        return out

    def played(self):
        return [t for t, bs in self.buttons.items() if any(b.invoked for b in bs)]

    def window(self):
        library = Ctrl("DataGridControl", "Your Library",
                       [song_row(3, "Hindi Pinned Downloaded Playlist")[0]])
        doc = Ctrl("DocumentControl", "Spotify - Hindi", [self.grid])
        return Ctrl("WindowControl", "Spotify Premium", [library, doc])


class RoutingTest(unittest.TestCase):
    def test_the_words(self):
        for said, n in (("open Spotify and play the third song on the list.", 3),
                        ("play track number 2", 2), ("teesra gaana chala do", 3),
                        ("play the first song", 1)):
            self.assertEqual(brain.nth_song(said), {"n": n}, said)
        for said in ("play the third video on this list", "play the second song on youtube",
                     "the third song was great", "open Spotify"):
            self.assertIsNone(brain.nth_song(said), said)


class ThirdSongAudit1204(unittest.TestCase):
    """Audit 2026-12-04 17:16: "Play the third song from my Hindi playlist" took 50 s."""

    SAID = "Play the third song from my Hindi playlist."

    def test_a_library_row_may_carry_what_spotify_adds(self):
        rx = spotify.library_row_rx("Hindi")
        for name in ("Hindi", "Hindi Playlist \u2022 Kiran",
                     "Hindi Pinned Downloaded Playlist \u2022 Kiran",
                     "hindi pinned playlist \u2022 Kiran"):
            self.assertTrue(rx.search(name), name)
        for name in ("Hindi Hits", "Hindi Hits Playlist \u2022 X", "Old Hindi"):
            self.assertFalse(rx.search(name), name)

    def test_a_missed_library_row_logs_the_rows_it_saw(self):
        win = window("Home", [])
        with self.assertLogs("jarvis", level="INFO") as cap:
            got = spotify.open_from_library(win, spotify.library_row_rx("Gym"),
                                            sleep=lambda s: None)
        self.assertEqual(got, "")
        text = "\n".join(cap.output)
        self.assertIn("no library row matches", text)
        self.assertIn("rows seen (1)", text)
        self.assertIn("Hindi", text)


class FollowUp1204(unittest.TestCase):
    """Audit 2026-12-04 17:33 / 17:34 (second live run)."""

    def test_the_list_is_kept_however_he_says_it(self):
        for said in ("Play the third song from my Hindi playlist.",
                     "play the third song from Hindi playlist",
                     "Play the third song from Hindi.",
                     "play the third song in my hindi list",
                     "play the third song from hindi and then pause"):
            self.assertEqual(brain.nth_song(said), {"n": 3, "list": "hindi"}, said)
        for said in ("play the third song on the list", "play the third song from the top",
                     "play the third song", "play the third song on spotify"):
            self.assertEqual(brain.nth_song(said), {"n": 3}, said)

if __name__ == "__main__":
    unittest.main()
