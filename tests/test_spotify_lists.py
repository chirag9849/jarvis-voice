"""Reading his Spotify lists for the name dictionary (jarvis/spotify.py's read-only
helpers, scripts/refresh_vocab.py's Spotify part; design note: "liked songs
... the top 200, 300 songs and the latest 200, 300, just the names").

A made-up Spotify window built from plain objects shaped like the real UI Automation
tree (read live 2026-11-18 10:26): virtualized track grids that only hold the rows
around the scroll position, a virtualized library, "Go back", the player bar. Nothing
here touches the real Spotify, windows, keys, the network or data/. Deterministic: no
real sleeps, a fake clock."""
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import spotify

ROOT = Path(__file__).resolve().parent.parent
SCROLL = 10004


def load_refresh():
    spec = importlib.util.spec_from_file_location("refresh_vocab_t",
                                                  ROOT / "scripts" / "refresh_vocab.py")
    rv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rv)
    return rv


class Ctrl:
    """A control: kind, name, children (a list or a function), parent, patterns."""

    def __init__(self, kind, name="", kids=(), scroll=None, on_invoke=None, log=None):
        self.ControlTypeName = kind
        self.Name = name
        self._kids = kids
        self._scroll = scroll
        self._on_invoke = on_invoke
        self._log = log
        self.parent = None
        self.NativeWindowHandle = 4242
        if not callable(kids):
            for k in kids:
                k.parent = self

    def GetChildren(self):
        kids = self._kids() if callable(self._kids) else list(self._kids)
        for k in kids:
            k.parent = self
        return kids

    def GetParentControl(self):
        return self.parent

    def GetPattern(self, pid):
        return self._scroll if pid == SCROLL else None

    def GetInvokePattern(self):
        ctrl = self

        class Invoke:
            def Invoke(self):
                if ctrl._log is not None:
                    ctrl._log.append(ctrl.Name)
                if ctrl._on_invoke is None:
                    raise AssertionError(f"invoked {ctrl.Name!r}")
                ctrl._on_invoke()
        return Invoke()


class Scroll:
    """ScrollPattern of a virtualized list: `n` rows, `visible` on screen. Rendering
    lags `lag` reads behind a scroll, like Spotify drawing the new rows later."""

    def __init__(self, n, visible=15, overscan=8, lag=0, pct=0.0):
        self.n, self.visible, self.overscan, self.lag = n, visible, overscan, lag
        self.VerticallyScrollable = n > visible
        self.VerticalScrollPercent = pct
        self.VerticalViewSize = min(100.0, 100.0 * visible / max(1, n))
        self.shown = self._range()
        self._pending = 0
        self.sets = []

    def _range(self):
        top = round(self.VerticalScrollPercent / 100 * max(0, self.n - self.visible))
        return range(max(0, top - self.overscan), min(self.n, top + self.visible + self.overscan))

    def SetScrollPercent(self, h, v):
        self.sets.append(v)
        self.VerticalScrollPercent = max(0.0, min(100.0, v))
        self._pending = self.lag + 1

    def rows_now(self):
        if self._pending:
            self._pending -= 1
            if not self._pending:
                self.shown = self._range()
        return self.shown


def track_row(pos, title, artists, album="Album", gone=False, log=None):
    if gone:
        name = f"{pos} Play by Various Artists"
        cells = [Ctrl("DataItemControl", name, [Ctrl("GroupControl", "", [
                     Ctrl("TextControl", str(pos)),
                     Ctrl("ButtonControl", "Play by Various Artists", log=log)])]),
                 Ctrl("DataItemControl", "Explicit Various Artists", [
                     Ctrl("ImageControl", "Explicit"),
                     Ctrl("GroupControl", "", [Ctrl("TextControl", "Various Artists")])]),
                 Ctrl("DataItemControl", ""),
                 Ctrl("DataItemControl", "Jun 6, 2025")]
        return Ctrl("DataItemControl", name + " Explicit Various Artists", cells)
    by = ", ".join(artists)
    name = f"{pos} Play {title} by {by}"
    links = []
    for i, a in enumerate(artists):
        if i:
            links.append(Ctrl("TextControl", ", "))
        links.append(Ctrl("HyperlinkControl", a, [Ctrl("TextControl", a)]))
    cells = [
        Ctrl("DataItemControl", f"{pos} Play {title} by {by}", [Ctrl("GroupControl", "", [
            Ctrl("TextControl", str(pos)),
            Ctrl("ButtonControl", f"Play {title} by {by}", log=log)])]),
        Ctrl("DataItemControl", f"{title} Available offline {by}", [
            Ctrl("ImageControl", ""),
            Ctrl("GroupControl", "", [Ctrl("TextControl", title)]),
            Ctrl("ImageControl", "Available offline"),
            Ctrl("GroupControl", "", links)]),
        Ctrl("DataItemControl", album, [Ctrl("HyperlinkControl", album,
                                              [Ctrl("TextControl", album)])]),
        Ctrl("DataItemControl", "1 week ago", [Ctrl("TextControl", "1 week ago")]),
        Ctrl("DataItemControl", f"Add to playlist 2:41 More options for {title}", [
            Ctrl("ButtonControl", "Add to playlist", log=log),
            Ctrl("TextControl", "2:41"),
            Ctrl("ButtonControl", f"More options for {title} by {by}", log=log)])]
    return Ctrl("DataItemControl", f"{name} {title} Available offline", cells)


def songs(prefix, n, gone=()):
    return [(i, f"{prefix} {i}", [f"Artist {i % 7}", f"Feat {i % 3}"], i in gone)
            for i in range(1, n + 1)]


class FakeSpotify:
    """The app: a page history, a library, track lists, the player bar."""

    PLAYLIST_ROWS = {"Liked Songs": "Liked Songs Pinned Downloaded Playlist • Kiran"}

    def __init__(self, lists, library, page="Home", lag=0, start_scroll=0.0):
        self.invoked = []                     # every Invoke, by control name
        self.lists = lists                    # title -> [(pos, title, artists, gone)]
        self.history = [page]
        self.scrolls = {t: Scroll(len(rows), lag=lag, pct=start_scroll)
                        for t, rows in lists.items()}
        self.lib_rows = library
        self.lib_scroll = Scroll(len(library), visible=10, overscan=3, pct=5.0)
        self.row_cache = {}
        self.playing = "Spotify is open, paused."
        self.win = Ctrl("WindowControl", "Spotify Premium", self._top)

    @property
    def page(self):
        return self.history[-1]

    def go(self, title):
        self.history.append(title)

    def back(self):
        if len(self.history) > 1:
            self.history.pop()

    def _row(self, title, i):
        k = (title, i)
        if k not in self.row_cache:
            pos, t, artists, gone = self.lists[title][i]
            self.row_cache[k] = track_row(pos, t, artists, gone=gone, log=self.invoked)
        return self.row_cache[k]

    def _grid_rows(self, title):
        rows = [Ctrl("DataItemControl", "# Title 50 Album 50 Date added 50 Duration")]
        rows += [self._row(title, i) for i in self.scrolls[title].rows_now()]
        return rows

    def _lib_kids(self):
        out = []
        for i in self.lib_scroll.rows_now():
            name = self.lib_rows[i]
            title = name.split(" Playlist")[0].split(" Pinned")[0]
            target = title if title in self.lists else None
            btn = Ctrl("ButtonControl", name, log=self.invoked,
                       on_invoke=(lambda t=target: self.go(t)) if target else
                       (lambda: None))
            out.append(Ctrl("DataItemControl", name, [Ctrl("DataItemControl", name, [
                Ctrl("GroupControl", title, [btn, Ctrl("GroupControl", "")])])]))
        return out

    def _doc_name(self):
        p = self.page
        if p in ("Home", "Liked Songs"):
            return f"Spotify \u2013 {p}"
        return f"{p} | Spotify Playlist"

    def _main(self):
        p = self.page
        kids = [Ctrl("TextControl", p)]
        if p in self.lists:
            grid = Ctrl("DataGridControl", p, lambda: self._grid_rows(p))
            kids += [Ctrl("GroupControl", "", [
                Ctrl("ButtonControl", f"Play {p}", log=self.invoked),
                Ctrl("ComboBoxControl", "", [Ctrl("TextControl", "Recently added")])]),
                Ctrl("GroupControl", "", [grid])]
            scroller = Ctrl("GroupControl", "", [Ctrl("GroupControl", f"Spotify \u2013 {p}",
                                                       kids)], scroll=self.scrolls[p])
        else:
            scroller = Ctrl("GroupControl", "", kids)
        return Ctrl("DocumentControl", self._doc_name(), [scroller])

    def _top(self):
        lib_grid = Ctrl("DataGridControl", "Your Library", self._lib_kids)
        return [Ctrl("PaneControl", "", [
            Ctrl("GroupControl", "", [
                Ctrl("ButtonControl", "Go back", log=self.invoked, on_invoke=self.back),
                Ctrl("ButtonControl", "Go forward", log=self.invoked),
                Ctrl("ComboBoxControl", "What do you want to play?")]),
            Ctrl("GroupControl", "", [Ctrl("GroupControl", "", [lib_grid],
                                           scroll=self.lib_scroll)]),
            Ctrl("PaneControl", "Chrome Legacy Window", [self._main()]),
            Ctrl("GroupControl", "Now playing bar", [
                Ctrl("ButtonControl", "Play", log=self.invoked),
                Ctrl("DataGridControl", "Related music videos", [
                    track_row(1, "Some video", ["Someone"], log=self.invoked)])])])]


LIBRARY = (["Liked Songs Pinned Downloaded Playlist • Kiran",
            "Meetha Paani Pinned Playlist • Kiran"]
           + [f"Album {i} Album • Someone" for i in range(30)]
           + ["Your All-Time Top Songs Playlist • Made for Kiran",
              "Play It Loud Playlist • Kiran"]
           + [f"Artist {i} Artist" for i in range(20)]
           + ["Your Top Songs 2024 Playlist • Spotify",
              "On Repeat Playlist • Made for Kiran"])


def app(page="Home", lag=0, liked=748, top=121, gone=(176, 177), start_scroll=0.0):
    lists = {"Liked Songs": songs("Liked", liked, gone),
             "Your All-Time Top Songs": songs("Top", top),
             "Your Top Songs 2024": songs("Year", 100),
             "On Repeat": songs("Repeat", 30)}
    return FakeSpotify(lists, LIBRARY, page=page, lag=lag, start_scroll=start_scroll)


NO_SLEEP = lambda s: None  # noqa: E731


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Parsing(unittest.TestCase):
    def test_page_titles(self):
        self.assertEqual(spotify.page_title("Spotify \u2013 Liked Songs"), "Liked Songs")
        self.assertEqual(spotify.page_title("Your All-Time Top Songs | Spotify Playlist"),
                         "Your All-Time Top Songs")
        self.assertEqual(spotify.page_title("Search for kesariya | Spotify"),
                         "Search for kesariya | Spotify")

    def test_desktop_row_title_text_artists_links_not_the_album(self):
        r = track_row(3, "You (feat. Travis Scott)", ["Don Toliver", "Travis Scott"],
                      album="Life of a DON")
        self.assertEqual(spotify.row_track(r), {"pos": 3, "title": "You (feat. Travis Scott)",
                                                "artists": ["Don Toliver", "Travis Scott"]})

    def test_a_song_gone_from_spotify_is_no_song(self):
        self.assertIsNone(spotify.row_track(track_row(176, "", [], gone=True)))

    def test_web_layout_title_link_first(self):
        r = Ctrl("DataItemControl", "1 Kesariya Pritam", [
            Ctrl("DataItemControl", "1", [Ctrl("TextControl", "1")]),
            Ctrl("DataItemControl", "", [
                Ctrl("HyperlinkControl", "Kesariya", [Ctrl("TextControl", "Kesariya")]),
                Ctrl("HyperlinkControl", "Pritam", [Ctrl("TextControl", "Pritam")])])])
        self.assertEqual(spotify.row_track(r),
                         {"pos": 1, "title": "Kesariya", "artists": ["Pritam"]})

    def test_header_and_side_grids_are_not_track_lists(self):
        a = app("Liked Songs")
        grid = spotify.track_grid(a.win)
        self.assertEqual(grid.Name, "Liked Songs")         # not Your Library (first)
        self.assertEqual([spotify._row_pos(r) for r in spotify.track_rows(grid)][:2], [1, 2])
        self.assertIsNone(spotify.track_grid(app("Home").win))   # not Related music videos

    def test_current_page_and_sort(self):
        a = app("Liked Songs")
        self.assertEqual(spotify.current_page(a.win), "Liked Songs")
        self.assertEqual(spotify.sort_order(a.win), "Recently added")
        self.assertEqual(spotify.current_page(app("Home").win), "Home")
        self.assertEqual(spotify.sort_order(app("Home").win), "")   # not the search box


class ReadTracks(unittest.TestCase):
    def check(self, got, n):
        self.assertEqual([t["pos"] for t in got], [p for p in range(1, n + 3)
                                                     if p not in (176, 177)][:n])

    def test_latest_300_liked_in_order_scroll_put_back(self):
        a = app("Liked Songs", start_scroll=12.5)
        rep = {}
        got = spotify.read_tracks(a.win, "Liked Songs", 300, sleep=NO_SLEEP, report=rep)
        self.assertEqual(len(got), 300)
        self.check(got, 300)
        self.assertEqual(got[0], {"pos": 1, "title": "Liked 1",
                                  "artists": ["Artist 1", "Feat 1"]})
        self.assertEqual(rep, {"skipped": [176, 177], "missing": []})
        sc = a.scrolls["Liked Songs"]
        self.assertEqual(sc.sets[0], 0.0)                  # from the top
        self.assertEqual(sc.sets[-1], 12.5)                # put back where he left it
        self.assertEqual(a.invoked, [])                    # nothing pressed

    def test_slow_drawing_still_misses_no_row(self):
        a = app("Liked Songs", lag=3)
        rep = {}
        got = spotify.read_tracks(a.win, "Liked Songs", 300, sleep=NO_SLEEP, report=rep)
        self.check(got, 300)
        self.assertEqual(rep["missing"], [])

    def test_a_short_list_ends_at_its_end(self):
        a = app("Your All-Time Top Songs")
        got = spotify.read_tracks(a.win, "Your All-Time Top Songs", 300, sleep=NO_SLEEP)
        self.assertEqual([t["pos"] for t in got], list(range(1, 122)))
        self.assertLess(len(a.scrolls["Your All-Time Top Songs"].sets), 40)

    def test_no_list_on_the_page_raises(self):
        with self.assertRaises(RuntimeError):
            spotify.read_tracks(app("Home").win, "Liked Songs", 10, sleep=NO_SLEEP)


class Library(unittest.TestCase):
    def test_finds_a_row_further_down_and_opens_it_like_a_click(self):
        a = app("Home")
        name = spotify.open_from_library(a.win, spotify.TOP_LISTS, sleep=NO_SLEEP)
        self.assertEqual(name, "Your All-Time Top Songs Playlist • Made for Kiran")
        self.assertEqual(a.page, "Your All-Time Top Songs")
        self.assertEqual(a.invoked, [name])                 # its own button, nothing else
        self.assertEqual(a.lib_scroll.VerticalScrollPercent, 5.0)   # put back

    def test_every_library_name(self):
        names = spotify.library_names(app().win, sleep=NO_SLEEP)
        self.assertEqual(set(names), set(LIBRARY))
        self.assertEqual([n for n in names if spotify.TOP_LISTS.match(n)],
                         ["Your All-Time Top Songs Playlist • Made for Kiran",
                          "Your Top Songs 2024 Playlist • Spotify",
                          "On Repeat Playlist • Made for Kiran"])

    def test_never_a_play_button_and_not_found_is_empty(self):
        a = app()
        self.assertEqual(spotify.open_from_library(a.win, r"^Play It Loud", sleep=NO_SLEEP),
                         "")                                # its button says "Play ..."
        self.assertEqual(spotify.open_from_library(a.win, r"^Nothing like this",
                                                   sleep=NO_SLEEP), "")
        self.assertEqual(a.invoked, [])

    def test_go_back_and_wait_page(self):
        a = app("Home")
        spotify.open_from_library(a.win, spotify.LIKED, sleep=NO_SLEEP)
        clock = Clock()
        self.assertIsNotNone(spotify.wait_page(a.win, "Liked Songs", 5, clock.sleep, clock))
        self.assertIsNone(spotify.wait_page(a.win, "On Repeat", 5, clock.sleep, clock))
        self.assertTrue(spotify.go_back(a.win))
        self.assertEqual(spotify.current_page(a.win), "Home")


class Collect(unittest.TestCase):
    """refresh_vocab.collect_spotify end to end on the fake app."""

    def setUp(self):
        self.rv = load_refresh()
        self.clock = Clock()
        self.gave_back = []
        self.killed = 0
        self.opened = []

    def run_collect(self, a, running=True, page_fills=True, top_n=300, recent_n=300):
        state = {"up": running}

        def window():
            if not state["up"]:
                return None
            return a.win if page_fills or running else Ctrl("WindowControl", "Spotify",
                                                             [Ctrl("DocumentControl", "")])

        def open_uri(uri):
            self.opened.append(uri)
            state["up"] = True

        def kill():
            self.killed += 1
            state["up"] = False

        patches = [
            mock.patch.object(spotify, "_spotify_window", side_effect=window),
            mock.patch.object(spotify, "state", side_effect=lambda: a.playing),
            mock.patch.object(self.rv, "_spotify_running", return_value=running),
            mock.patch.object(self.rv, "_open_uri", side_effect=open_uri),
            mock.patch.object(self.rv, "_kill_spotify", side_effect=kill),
            mock.patch.object(self.rv, "_front", return_value=777),
            mock.patch.object(self.rv, "_give_back", side_effect=self.gave_back.append),
            mock.patch.object(self.rv, "say"),
            mock.patch("jarvis.winfocus.bring_to_front",
                       side_effect=AssertionError("Spotify brought up")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return self.rv.collect_spotify(top_n, recent_n, sleep=self.clock.sleep,
                                       clock=self.clock, page_wait=10.0)

    def test_running_spotify_reads_both_and_goes_back_to_its_page(self):
        a = app("Home", start_scroll=0.0)
        out = self.run_collect(a, running=True)
        self.assertEqual(len(out["spotify_recent"]), 300)
        self.assertEqual(out["spotify_recent"][0], {"title": "Liked 1",
                                                    "artists": ["Artist 1", "Feat 1"]})
        tops = out["spotify_top"]
        self.assertEqual(len(tops), 251)                    # 121 + 100 + 30, all of them
        self.assertEqual(tops[0]["title"], "Top 1")         # all-time first
        self.assertEqual(tops[121]["title"], "Year 1")      # then the newest year
        self.assertEqual(tops[221]["title"], "Repeat 1")
        self.assertEqual(a.page, "Home")                    # back where it was
        self.assertEqual(self.killed, 0)
        self.assertEqual(self.opened, [])                   # no links, no focus moves
        pressed = [n for n in a.invoked if n not in LIBRARY and n != "Go back"]
        self.assertEqual(pressed, [])                       # never Play, like, add...
        self.assertTrue(any("Liked Songs: 2 rows are no longer songs" in n
                            for n in out["notes"]))

    def test_cold_start_opens_on_liked_songs_and_closes_after(self):
        a = app("Liked Songs")
        out = self.run_collect(a, running=False, top_n=50, recent_n=40)
        self.assertEqual(self.opened, [spotify.LIKED_URI])
        self.assertEqual(len(out["spotify_recent"]), 40)
        self.assertEqual(len(out["spotify_top"]), 50)
        self.assertEqual(self.killed, 1)
        self.assertIn(777, self.gave_back)

    def test_cold_start_page_never_fills_two_starts_then_fails_cleanly(self):
        a = app("Liked Songs")
        with self.assertRaises(RuntimeError):
            self.run_collect(a, running=False, page_fills=False)
        self.assertEqual(self.opened, [spotify.LIKED_URI, spotify.LIKED_URI])
        self.assertEqual(self.killed, 2)                    # between the starts, at the end
        self.assertIn(777, self.gave_back)

    def test_playback_change_is_reported(self):
        a = app("Liked Songs")
        orig = spotify.read_tracks

        def read(*args, **kw):
            a.playing = "Spotify is playing: Something."
            return orig(*args, **kw)
        with mock.patch.object(spotify, "read_tracks", side_effect=read):
            out = self.run_collect(a, running=True, top_n=5, recent_n=5)
        self.assertTrue(any(n.startswith("playback changed") for n in out["notes"]))


class MainFile(unittest.TestCase):
    def test_spotify_only_keeps_youtube_and_writes_songs(self):
        rv = load_refresh()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vocab.json"
            p.write_text(json.dumps({"youtube_channels": [{"name": "A", "handle": "@a"}]}),
                         encoding="utf-8")
            sp = {"spotify_top": [{"title": "Top", "artists": ["X"]}],
                  "spotify_recent": [{"title": "New", "artists": ["Y", "X"]}], "notes": []}
            with mock.patch.object(rv, "collect_spotify", return_value=sp), \
                    mock.patch.object(rv, "collect_youtube",
                                      side_effect=AssertionError("no YouTube")), \
                    mock.patch.object(rv, "say"):
                rv.main(["--only", "spotify", "--out", str(p)])
            out = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(out["youtube_channels"], [{"name": "A", "handle": "@a"}])
        self.assertEqual(out["spotify_recent"], sp["spotify_recent"])
        self.assertEqual(out["spotify_artists"], ["X", "Y"])
        self.assertTrue(re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d$", out["updated"]))


if __name__ == "__main__":
    unittest.main()
