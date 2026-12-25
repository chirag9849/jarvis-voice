"""Fixes from the 2026-11-18 probes of everyday PC / web / media requests.

A drives and paths, B a site's own search, C window actions on web apps in Brave tabs,
D youtube_open / pick_video on a given screen, E Claude credit phrases, F YouTube list
pages are no videos, G Netflix's next episode, H controls that failed (Netflix
subtitles, YouTube speed, skip intro), I Spotify's Liked Songs, and the media pause
fallback review. Everything that would touch a window, key, Explorer, Brave, media or
the mouse is faked; no network, no Claude, no real sleeps."""
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, commands, control, credit, files, media, spotify, tools
from jarvis.media import Session

DRIVES = mock.patch.object(files, "drive_letters", return_value=["C", "E", "F"])
# A fixed action that "couldn't" tries the screen agent: its real window lookup and a
# real ScreenTask must never run here (review 2026-11-18).
NO_SCREEN = mock.patch.object(tools.Tools, "_run_screen",
                              return_value="(the screen agent, faked in tests)")


def setUpModule():
    DRIVES.start()
    NO_SCREEN.start()


def tearDownModule():
    DRIVES.stop()
    NO_SCREEN.stop()


def fake_index(rows) -> files.FileIndex:
    fi = files.FileIndex.__new__(files.FileIndex)
    fi._lock = threading.Lock()
    fi.building = False
    fi.there = lambda path: True     # these files are on no disk
    now = time.time()
    fi.entries = [(p, d, p.rsplit("\\", 1)[-1].lower(), now) for p, d in rows]
    return fi


ROWS = [
    (r"C:\Users\Me\Downloads", True),
    (r"C:\Users\Me\Documents\Audacity4\Projects", True),
    (r"E:\Study", True),
    (r"E:\Study\Career Prep", True),
    (r"E:\Data E-Kit", True),
    (r"E:\Steam\userdata\1\ugc\download", True),
    (r"F:\Download", True),
    (r"F:\Saved Downloads", True),
    (r"F:\Saved Downloads\Rick and Morty 2013 Season 7 Complete 1080p BluRay x264 [i_c]", True),
    (r"F:\Projects", True),
    (r"F:\Old\Projects", True),
    (r"E:\Projects\Movie Quote Bot", True),
]


class FakeMemory:
    def __init__(self):
        self.data = {"places": {}, "facts": [], "devices": {}}
        self.saved = []

    def place(self, name):
        return None

    def show(self, title):
        return None

    def remember(self, table, text, name=None):
        self.saved.append((table, text, name))


def make_tools(rows=ROWS) -> tools.Tools:
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = {"general": {"browser": "", "video_full_screen": False}}
    t.memory = FakeMemory()
    t.files = fake_index(rows)
    return t


# ---- A. drives and paths ---------------------------------------------------------------

class DrivesAndPathsTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(files, "HOME", r"c:\users\me")
        p.start()
        self.addCleanup(p.stop)
        self.fi = fake_index(ROWS)

    def test_drive_words(self):
        self.assertEqual(files.split_drive("C drive"), ("C", ""))
        self.assertEqual(files.split_drive("the E drive"), ("E", "the"))
        self.assertEqual(files.split_drive("drive f"), ("F", ""))
        self.assertEqual(files.split_drive(r"F:\Downloads"), ("F", "Downloads"))
        self.assertEqual(files.split_drive("the download folder in F drive"),
                         ("F", "the download folder"))
        for not_a_drive in ("Google Drive", "my hard drive", "a drive",
                            "Star Wars Episode V: The Empire Strikes Back"):
            self.assertIsNone(files.split_drive(not_a_drive)[0], not_a_drive)

    def test_a_drive_opens_its_root_and_a_missing_drive_says_so(self):
        self.assertEqual(files.direct_place("C drive"), "C:\\")
        self.assertEqual(files.direct_place("Open the E drive"), "E:\\")
        self.assertEqual(files.direct_place("F:"), "F:\\")
        with self.assertRaises(files.NoDrive) as e:
            files.direct_place("D drive")
        self.assertEqual(str(e.exception), "There's no D drive. Your drives are C, E and F.")
        self.assertIsNone(files.direct_place("F drive movies"))       # needs a search

    def test_an_existing_path_is_used_as_it_is(self):
        with mock.patch.object(files.os.path, "exists", side_effect=lambda p: p == r"E:\Study"):
            self.assertEqual(files.direct_place(r"E:\Study"), r"E:\Study")
            self.assertIsNone(files.direct_place(r"F:\Downloads"))   # not there: search

    def top(self, q, kind="folder"):
        hits = self.fi.search(q, kind)
        return hits[0].path if hits and hits[0].score >= 0.5 else None

    def test_one_letter_words_never_match(self):
        # "Open C drive" opened "...[i_c]"; "Open the E drive" opened "Data E-Kit".
        self.assertEqual(self.fi.search("C drive", "folder"), [])
        self.assertEqual(self.fi.search("the E drive", "folder"), [])

    def test_the_named_drive_and_the_exact_name_win(self):
        # "the download folder in F drive" opened F:\Saved Downloads.
        self.assertEqual(self.top(r"F:\Downloads"), r"F:\Download")
        self.assertEqual(self.top("the download folder in F drive"), r"F:\Download")
        self.assertEqual(self.top("downloads"), r"C:\Users\Me\Downloads")
        self.assertEqual(self.top("saved downloads"), r"F:\Saved Downloads")
        self.assertIsNone(self.top("E drive saved downloads"))       # not on E

    def test_singular_plural_only_for_the_whole_name(self):
        # "downloads" finds "Download"; "movies" never finds "Movie Quote Bot".
        self.fi.entries = [e for e in self.fi.entries if "Users" not in e[0]]
        self.assertEqual(self.top("downloads"), r"F:\Download")
        self.assertIsNone(self.top("movies"))

    def test_saving_a_place_needs_one_clear_folder(self):
        self.assertEqual(self.fi.folder_for(r"E:\Study\Careers"), r"E:\Study\Career Prep")
        self.assertEqual(self.fi.folder_for("F drive projects"), None)  # two on F
        self.assertEqual(self.fi.folder_for("F:\\Old\\Projects"), r"F:\Old\Projects")
        self.assertIsNone(self.fi.folder_for("projects"))               # three of them
        self.assertIsNone(self.fi.folder_for("E drive projects"))       # none on E


class OpenPlaceTest(unittest.TestCase):
    def plan(self, query, kind="folder"):
        t = make_tools()
        with mock.patch.object(tools, "safe_to_open", return_value=True):
            return t.plan("open_place", {"query": query, "kind": kind})

    def test_drive_roots_open_directly(self):
        plan = self.plan("C drive")
        self.assertEqual(plan.label, "C drive")
        with mock.patch.object(tools.os, "startfile") as start:
            self.assertIsNone(plan.run())
        start.assert_called_once_with("C:\\")

    def test_missing_drive_is_said_not_guessed(self):
        with self.assertRaises(tools.ToolError) as e:
            self.plan("D drive")
        self.assertIn("There's no D drive", str(e.exception))

    def test_not_on_the_named_drive_but_on_another(self):
        plan = self.plan("E drive saved downloads")
        with mock.patch.object(tools.os, "startfile") as start:
            out = plan.run()
        start.assert_called_once_with(r"F:\Saved Downloads")
        self.assertIn("isn't on the E drive", out)

    def test_nothing_on_the_named_drive(self):
        # Not a loose match elsewhere either (E:\Projects\Movie Quote Bot).
        with self.assertRaises(tools.ToolError) as e:
            self.plan("F drive movies")
        self.assertIn("on the F drive", str(e.exception))

    def test_this_pc(self):
        t = make_tools()
        for name, query in (("open_place", {"query": "This PC"}),
                            ("open_app", {"name": "my computer"})):
            plan = t.plan(name, query)
            self.assertEqual(plan.label, "This PC")
            with mock.patch.object(tools.subprocess, "Popen") as popen:
                plan.run()
            popen.assert_called_once_with(["explorer.exe", "shell:MyComputerFolder"])


class RememberPlaceTest(unittest.TestCase):
    def remember(self, text, name):
        t = make_tools()
        plan = t.plan("remember", {"text": text, "kind": "place", "name": name})
        out = plan.run()
        return plan, out, t.memory.saved

    def test_missing_drive_is_a_note_and_says_so(self):
        # 2026-11-17 probe: saved C:\...\Audacity4\Projects though there's no D drive.
        plan, out, saved = self.remember(r"D:\Projects", "projects")
        self.assertEqual(saved, [("facts", r"projects: D:\Projects", None)])
        self.assertIn("There's no D drive", out)
        self.assertIn("note", out)

    def test_one_clear_folder_is_saved(self):
        plan, out, saved = self.remember(r"E:\Study\Careers", "career stuff")
        self.assertEqual(saved, [("places", r"E:\Study\Career Prep", "career stuff")])
        self.assertIn("career stuff", plan.label)

    def test_unclear_is_never_claimed(self):
        _, out, saved = self.remember("projects", "projects")
        self.assertEqual(saved[0][0], "facts")
        self.assertIn("couldn't find that folder", out)


# ---- B. a site's own search -------------------------------------------------------------

class SiteSearchTest(unittest.TestCase):
    def url(self, args):
        t = make_tools()
        plan = t.plan("web_search", args)
        with mock.patch.object(tools.Tools, "_browse") as browse:
            plan.run()
        return plan.label, browse.call_args.args[0]

    def test_words_naming_the_site(self):
        label, url = self.url({"query": "wireless earbuds on Amazon"})
        self.assertEqual(url, "https://www.amazon.in/s?k=wireless+earbuds")
        self.assertEqual(label, "Amazon search  ·  wireless earbuds")
        _, url = self.url({"query": "Search Behance for logo designs"})
        self.assertEqual(url, "https://www.behance.net/search/projects?search=logo+designs")
        _, url = self.url({"query": "iphone 17 price on flipkart"})
        self.assertEqual(url, "https://www.flipkart.com/search?q=iphone+17+price")

    def test_the_site_argument(self):
        _, url = self.url({"query": "logo designs", "site": "Behance"})
        self.assertIn("behance.net/search/projects?search=logo+designs", url)
        _, url = self.url({"query": "cats", "site": "youtube"})
        self.assertEqual(url, "https://www.youtube.com/results?search_query=cats")
        _, url = self.url({"query": "earbuds", "site": "instagram"})     # no search page
        self.assertEqual(url, "https://www.google.com/search?q=earbuds+instagram")

    def test_ordinary_searches_stay_google(self):
        for q in ("weather in delhi", "what's new on netflix", "how to return an order on amazon",
                  "who is the CEO of Anthropic"):
            _, url = self.url({"query": q})
            self.assertTrue(url.startswith("https://www.google.com/search?q="), q)
        _, url = self.url({"query": "cold coffee recipe on google"})
        self.assertEqual(url, "https://www.google.com/search?q=cold+coffee+recipe")

    def test_never_chatgpt(self):
        self.assertIsNone(tools.site_search("chatgpt", "how to make cold coffee"))


# ---- C. window actions on a web app in a background tab ----------------------------------

class WebAppWindowTest(unittest.TestCase):
    def test_whatsapp_tab_is_shown_then_its_window_used(self):
        from jarvis import winfocus
        sel = mock.Mock()
        tab = SimpleNamespace(GetSelectionItemPattern=lambda: sel)
        win = SimpleNamespace(NativeWindowHandle=4242)
        # no WhatsApp app window (Windows' own window list since 2026-11-21)
        with mock.patch.object(winfocus, "top_windows", return_value=[]), \
                mock.patch.object(browser, "find_tab", return_value=(win, tab)) as find, \
                mock.patch.object(control.time, "sleep"):
            self.assertEqual(control.find_window("WhatsApp"), 4242)
        # WhatsApp's own tab, by its title shape (jarvis.sites, 2026-11-21).
        find.assert_called_once_with("WhatsApp", site="whatsapp")
        sel.Select.assert_called_once()

    def test_move_gmail_to_screen_two(self):
        from jarvis import stage
        world = mock.Mock()
        world.game.return_value = world.hung.return_value = False
        world.row.return_value, world.screen_of.return_value = stage.Row(77, 1, "brave.exe", "", "Brave"), 1
        world.rows.return_value = []
        with mock.patch.object(control, "find_window", return_value=77) as find, \
                mock.patch.object(stage, "WORLD", world), \
                mock.patch.object(control, "move_to_monitor", return_value=None) as move:
            self.assertIsNone(control.window("move", "Gmail", 2))
        find.assert_called_once_with("Gmail")
        move.assert_called_once_with(77, 2)

    def test_no_tab_no_window(self):
        from jarvis import winfocus
        with mock.patch.object(winfocus, "top_windows", return_value=[]), \
                mock.patch.object(browser, "find_tab", return_value=None), \
                mock.patch.object(browser, "tab_named", return_value=None):
            self.assertIsNone(control.find_window("Gmail"))
            self.assertIsNone(control.find_window("some notes"))


# ---- D. youtube_open / pick_video on a screen ---------------------------------------------

class OnAScreenTest(unittest.TestCase):
    def test_youtube_open_moves_what_came_up(self):
        self.assertEqual(tools.validate("youtube_open", {"query": "x", "monitor": 2}),
                         {"query": "x", "monitor": 2})
        t = make_tools()
        with mock.patch.object(tools.Tools, "_youtube_page", return_value="https://yt/@a"):
            plan = t.plan("youtube_open", {"query": "think school", "monitor": 2})
        self.assertIn("screen 2", plan.label)
        with mock.patch.object(tools.Tools, "_youtube_page", return_value="https://yt/@a"), \
                mock.patch.object(tools.Tools, "_browse") as browse, \
                mock.patch.object(control, "move_front_to", return_value=None) as move:
            plan.run()
        browse.assert_called_once_with("https://yt/@a")
        move.assert_called_once_with(2)

    def test_pick_video_moves_what_came_up(self):
        from jarvis import eyes
        t = make_tools()
        plan = t.plan("pick_video", {"n": 2, "query": "cold coffee", "monitor": 3})
        self.assertIn("screen 3", plan.label)
        with mock.patch.object(tools.Tools, "_youtube_page", return_value="https://yt/r"), \
                mock.patch.object(tools.Tools, "_browse"), \
                mock.patch.object(eyes, "get", return_value=object()), \
                mock.patch.object(browser, "wait_youtube_page", return_value=True), \
                mock.patch.object(browser, "pick_on_page", return_value=None) as pick, \
                mock.patch.object(control, "move_front_to", return_value=None) as move:
            self.assertIsNone(plan.run())
        pick.assert_called_once_with(2)
        move.assert_called_once_with(3)

    def test_open_app_moves_that_app_not_the_front_window(self):
        # 2026-11-24 00:51 "Open Spotify on third monitor" moved Brave (in front while
        # Spotify started).
        t = make_tools()
        plan = tools.Plan("Spotify", lambda: None)
        with mock.patch.object(tools.Tools, "_open_app", return_value=plan), \
                mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(control, "window", return_value=None) as win, \
                mock.patch.object(control, "move_front_to", return_value=None) as front:
            t.plan("open_app", {"name": "Spotify", "monitor": 3}).run()
        win.assert_called_once_with("move", "Spotify", 3, tabs=False)   # its own window only (2026-12-25)
        front.assert_not_called()

    def test_by_name_falls_back_to_the_front_window(self):
        t = make_tools()
        plan = tools.Plan("X", lambda: None)
        with mock.patch.object(tools.Tools, "_open_app", return_value=plan), \
                mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(control, "window", side_effect=RuntimeError("no")), \
                mock.patch.object(control, "move_front_to", return_value=None) as front:
            t.plan("open_app", {"name": "Reddit", "monitor": 2}).run()      # a site: its page is in front
        front.assert_called_once_with(2)


# ---- E. Claude credit -------------------------------------------------------------------

class CreditPhrasesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(credit, "FILE", Path(tmp.name) / "credit.json")
        p.start()
        self.addCleanup(p.stop)

    def test_more_ways_to_say_it(self):
        for said, want in [
                ("How much credit do I have left on Claude?", {}),
                ("Claude credit kitna hai?", {}),
                ("Claude ka balance kitna bacha hai?", {}),
                ("How much money is left in my Claude account?", {}),
                ("check my cloud credit", {}),
                ("I topped up Claude, it's 50 dollars now.", {"set": "50.00"}),
                ("My Anthropic balance is 63 dollars 40 cents.", {"set": "63.40"}),
                ("my Claude balance is 80", {"set": "80.00"}),
                ("My cloud credit is 42.5", {"set": "42.50"}),
                ("I topped up Claude to 60 dollars", {"set": "60.00"}),
                ("I recharged Claude with 20 dollars.", {"add": "20.00"}),
                ("I added 20 dollars to my Claude account", {"add": "20.00"})]:
            self.assertEqual(commands.match(said, "model"), ("credit", want), said)

    def test_other_money_talk_is_left_alone(self):
        for said in ["I spent 50 dollars on cloud storage", "my cloud storage is 50 gb",
                     "I added 20 dollars to my Google cloud", "how much credit do I have left",
                     "I paid 20 dollars for Claude", "my credit card balance is 500 dollars",
                     "I topped up my phone with 200 rupees", "claude kitna accha hai",
                     "what is cloud computing", "Claude is great, 10 out of 10"]:
            self.assertIsNone(commands.match(said, "model"), said)

    def test_safety_rules_count(self):
        # Model mode runs exactly: the PC never, shut down, three credit phrases, and
        # (2026-11-18, jarvis.spend) "resume Claude / ElevenLabs" and the spend tracker,
        # and (2026-11-18, jarvis.learnlocal) "how much is local now", and (2026-11-19,
        # jarvis.guardian) "what's next / what's on my plate".
        # Keep this list small and deliberate: everything else goes to the model.
        built = [build for _, build in commands._COMPILED[:commands.SAFETY_RULES]]
        self.assertEqual(len(built), 11)
        one_each = ["shut down the computer", "shut down", "my claude credit is 5 dollars",
                    "i added 5 dollars to claude", "how much claude credit is left",
                    "resume claude", "how much have we spent", "how much is local now",
                    "what's next"]
        for (rx, _), said in zip(commands._COMPILED, one_each):
            self.assertTrue(rx.match(commands.normalize(said)), said)
        self.assertEqual(commands.match("pause", "model"), None)
        self.assertEqual(commands.match("pause"), ("media", {"action": "pause"}))

    def test_a_top_up_adds_to_the_count(self):
        t = tools.Tools.__new__(tools.Tools)
        self.assertIn("don't know the total", t.plan("credit", {"add": "20"}).run())
        credit.set_balance(10)
        out = t.plan("credit", {"add": "20.00"}).run()
        self.assertIn("about $30.00", out)
        self.assertAlmostEqual(credit.remaining(), 30.0)


# ---- F. YouTube list pages are no videos --------------------------------------------------

def tab(name, selected=False):
    sel = SimpleNamespace(IsSelected=selected)
    return SimpleNamespace(ControlTypeName="TabItemControl", Name=name,
                           GetSelectionItemPattern=lambda: sel)


class ListPagesTest(unittest.TestCase):
    def setUp(self):
        browser._LIST_TITLES.clear()
        self.addCleanup(browser._LIST_TITLES.clear)

    def tabs(self, tabs, url="youtube.com/results?search_query=paneer+tikka+recipe",
             lists=False):
        import uiautomation as auto
        with mock.patch.object(browser, "app_windows", return_value=["win"]), \
                mock.patch.object(auto, "WalkControl", return_value=[(t, 1) for t in tabs]), \
                mock.patch.object(browser, "active_url", return_value=url):
            return browser.video_tabs("", lists=lists)

    TABS = [tab("paneer tikka recipe - YouTube", selected=True),
            tab("SIDEMEN FIRST TO ESCAPE THE MANSION - YouTube"),
            tab("Think School - YouTube")]

    def test_the_list_on_screen_is_no_video(self):
        titles = [h["title"] for h in self.tabs(self.TABS)]
        self.assertEqual(titles, ["SIDEMEN FIRST TO ESCAPE THE MANSION", "Think School"])

    def test_a_list_jarvis_opened_stays_a_list_in_the_background(self):
        tools._note_list("think school", "https://www.youtube.com/@ThinkSchool/videos")
        titles = [h["title"] for h in self.tabs(self.TABS)]
        self.assertEqual(titles, ["SIDEMEN FIRST TO ESCAPE THE MANSION"])
        every = self.tabs(self.TABS, lists=True)
        self.assertEqual([h["list"] for h in every], [True, False, True])

    def test_a_video_on_screen_is_a_video(self):
        tabs = [tab("SIDEMEN FIRST TO ESCAPE THE MANSION - YouTube", selected=True)]
        hits = self.tabs(tabs, url="youtube.com/watch?v=abcdefghijk")
        self.assertEqual([h["list"] for h in hits], [False])

    def test_the_model_sees_lists_apart(self):
        hits = [{"title": "SIDEMEN", "selected": False, "list": False},
                {"title": "paneer tikka recipe", "selected": True, "list": True}]
        with mock.patch.object(browser, "video_tabs", return_value=hits):
            line = browser.open_videos_summary()
        self.assertTrue(line.startswith("YouTube videos open in Brave (* = the tab on "
                                        "screen): SIDEMEN"))
        self.assertIn("YouTube list pages, not videos: * paneer tikka recipe.", line)

    def test_youtube_search_notes_its_page(self):
        t = make_tools()
        with mock.patch.object(tools.Tools, "_browse"):
            t.plan("youtube_search", {"query": "paneer tikka recipe"}).run()
        self.assertTrue(browser._is_list_title("Paneer Tikka Recipe"))
        self.assertFalse(browser._is_list_title("Paneer tikka in 10 minutes"))


# ---- G. Netflix's next episode ------------------------------------------------------------

NETFLIX_ON = Session("Brave", "Playing", "Netflix")
NETFLIX_PAUSED = Session("Brave", "Paused", "Netflix")


class FakeSessions:
    def __init__(self, sessions, fail_after=None):
        self._s, self.done, self.calls, self.fail_after = list(sessions), [], 0, fail_after

    def sessions(self):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise RuntimeError("helper gone")
        return list(self._s)

    def act(self, cmd, s):
        self.done.append((cmd, s.label()))
        now = {"pause": "Paused", "play": "Playing"}.get(cmd)      # Windows' list follows
        self._s = [replace(x, status=now) if now and x == s else x for x in self._s]
        return True

    def pause(self, sessions):
        return sum(self.act("pause", s) for s in sessions)


class NextEpisodeTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(control, "pick_app", side_effect=lambda app, action, *a: app)
        p.start()
        self.addCleanup(p.stop)

    def plan(self, sessions, front=False, name="next_episode", args=None):
        t = make_tools()
        t.memory.data["last_video"] = r"F:\TV\Show S01E01.mkv"
        with mock.patch.object(media, "shared", return_value=FakeSessions(sessions)), \
                mock.patch.object(control, "netflix_in_front", return_value=front), \
                mock.patch("jarvis.vlc.recents", return_value=([], 0.0)), \
                mock.patch("jarvis.vlc.window_title", return_value=""), \
                mock.patch.object(tools, "next_episode", return_value=r"F:\TV\Show S01E02.mkv"):
            return t.plan(name, args or {})

    def test_netflix_playing_gets_its_own_next_episode(self):
        plan = self.plan([NETFLIX_ON])
        self.assertEqual(plan.label, "Netflix  ·  next episode")
        with mock.patch.object(browser, "netflix_control", return_value=None) as nc:
            self.assertIsNone(plan.run())
        nc.assert_called_once_with("next_episode", "")

    def test_paused_netflix_counts_only_in_front(self):
        self.assertEqual(self.plan([NETFLIX_PAUSED], front=True).label,
                         "Netflix  ·  next episode")
        self.assertEqual(self.plan([NETFLIX_PAUSED], front=False).label, "▶  Show S01E02.mkv")
        self.assertEqual(self.plan([]).label, "▶  Show S01E02.mkv")

    def test_agla_episode_on_netflix(self):
        plan = self.plan([], name="netflix_open", args={"title": "agla episode"})
        self.assertEqual(plan.label, "Netflix  ·  next episode")
        plan = self.plan([], name="app_control", args={"app": "netflix", "action": "next"})
        self.assertEqual(plan.label, "Netflix  ·  next episode")


class NetflixEyesTest(unittest.TestCase):
    """browser.netflix_control with fake eyes, window and address bar."""

    def run_it(self, action, detail="", said="DONE", eyes_on=True, urls=("a", "b")):
        from jarvis import eyes
        res = SimpleNamespace(ok=said == "DONE", said=said, stopped=None)
        url = iter(urls)
        with mock.patch.object(control, "target_window", return_value=5), \
                mock.patch.object(browser, "netflix_player_ok", return_value=True), \
                mock.patch.object(eyes, "get", return_value=object() if eyes_on else None), \
                mock.patch.object(eyes, "fallback", return_value=(res.ok, res)) as fb, \
                mock.patch.object(browser, "active_url", side_effect=lambda *a, **k: next(url)), \
                mock.patch("uiautomation.ControlFromHandle", return_value="win"), \
                mock.patch.object(browser.time, "sleep"), \
                mock.patch.object(control, "_press") as press, \
                mock.patch.object(control, "user32",
                                  mock.Mock(**{"GetForegroundWindow.return_value": 5})):
            out = browser.netflix_control(action, detail)
        return out, fb, press

    def test_next_episode_clicks_and_checks_the_page_changed(self):
        out, fb, _ = self.run_it("next")
        self.assertIsNone(out)
        self.assertIn("Next Episode", fb.call_args.args[0])
        self.assertIn("netflix_player_ok", repr(fb.call_args.kwargs["page_ok"]))
        out, _, _ = self.run_it("next_episode", urls=("same", "same"))
        self.assertIn("didn't go to the next episode", out)
        out, _, _ = self.run_it("next_episode", said="NOT_FOUND")
        self.assertIn("no next episode", out)

    def test_subtitles_on_off_and_language(self):
        _, fb, _ = self.run_it("subtitles")
        self.assertIn("Turn its subtitles on", fb.call_args.args[0])
        _, fb, _ = self.run_it("captions", "hindi")
        self.assertIn("click Hindi", fb.call_args.args[0])
        _, fb, _ = self.run_it("subtitles", "off")
        self.assertIn("click Off", fb.call_args.args[0])

    def test_skip_intro_without_eyes_uses_netflix_key(self):
        out, fb, press = self.run_it("skip_intro", eyes_on=False)
        self.assertIsNone(out)
        fb.assert_not_called()
        press.assert_called_once_with(5, [], "s", 1)
        out, _, press = self.run_it("subtitles", eyes_on=False)
        self.assertIn("eyes", out)
        press.assert_not_called()

    def test_only_on_the_player_page(self):
        from jarvis import eyes
        with mock.patch.object(control, "target_window", return_value=5), \
                mock.patch.object(browser, "netflix_player_ok", return_value=False), \
                mock.patch.object(eyes, "fallback") as fb:
            self.assertIn("isn't playing a show", browser.netflix_control("skip_intro"))
        fb.assert_not_called()


# ---- H. speed, subtitles, skip intro --------------------------------------------------------

class ControlsTest(unittest.TestCase):
    def test_speed_words(self):
        self.assertEqual(control.speed_value("1.5x"), 1.5)
        self.assertEqual(control.speed_value("speed 1.5x", strict=True), 1.5)
        self.assertEqual(control.speed_value("normal"), 1.0)
        self.assertEqual(control.speed_value("double speed", strict=True), 2.0)
        self.assertIsNone(control.speed_value("ctrl+1", strict=True))   # a shortcut
        self.assertIsNone(control.speed_value("shift+.", strict=True))

    def test_what_the_box_says(self):
        d = control.describe
        self.assertEqual(d("youtube", "other", keys="speed 1.5x"), "speed 1.5x")
        self.assertEqual(d("youtube", "speed", keys="2"), "speed 2x")
        self.assertEqual(d("netflix", "subtitles"), "subtitles")
        self.assertEqual(d("netflix", "skip_intro"), "skip intro")
        self.assertEqual(d("youtube", "next_episode"), "next")
        self.assertEqual(d("youtube", "full_screen"), "full screen")
        self.assertEqual(d("youtube", "forward", 30), "forward 30 s")
        with self.assertRaises(control.BadKeys) as e:
            d("youtube", "skip_intro")
        self.assertIn("no Skip Intro", str(e.exception))
        with self.assertRaises(control.BadKeys):
            d("video player", "speed", keys="1.5")
        with self.assertRaises(control.BadKeys):
            d("youtube", "speed", keys="fast please")

    def test_youtube_speed_goes_down_then_up(self):
        fake = mock.Mock()
        fake.GetForegroundWindow.return_value = 9
        with mock.patch.object(control, "user32", fake), \
                mock.patch.object(control, "target_window", return_value=9), \
                mock.patch.object(control, "_press") as press:
            self.assertIsNone(control.youtube_speed(1.5))
            self.assertEqual(press.call_args_list, [mock.call(9, ["shift"], ",", 8),
                                                    mock.call(9, ["shift"], ".", 5)])
            press.reset_mock()
            self.assertIn("2x, the fastest", control.youtube_speed(3))
            self.assertEqual(press.call_args_list[-1], mock.call(9, ["shift"], ".", 7))
            press.reset_mock()
            self.assertIn("1.25x, the nearest", control.youtube_speed(1.3))
            press.reset_mock()
            control.youtube_speed(0.25)
            self.assertEqual(press.call_count, 1)                       # only down

    def test_app_control_routes_them(self):
        with mock.patch.object(control, "pick_app", side_effect=lambda a, b, *c: a), \
                mock.patch.object(browser, "netflix_control", return_value=None) as nc, \
                mock.patch.object(control, "youtube_speed", return_value=None) as sp:
            control.app_control("netflix", "subtitles", keys="English")
            nc.assert_called_once_with("subtitles", "English")
            control.app_control("youtube", "other", keys="speed 1.5x")
            sp.assert_called_once_with(1.5)

    def test_the_plan_no_longer_refuses(self):
        # 2026-11-18 probe: "I won't press speed 1.5x", "Netflix has no subtitles".
        t = make_tools()
        with mock.patch.object(control, "pick_app", side_effect=lambda a, b, *c: a):
            self.assertEqual(t.plan("app_control", {"app": "youtube", "action": "other",
                                                    "keys": "speed 1.5x"}).label,
                             "YouTube  ·  speed 1.5x")
            self.assertEqual(t.plan("app_control", {"app": "netflix",
                                                    "action": "subtitles"}).label,
                             "Netflix  ·  subtitles")
            with self.assertRaises(tools.ToolError):
                t.plan("app_control", {"app": "youtube", "action": "skip_intro"})

    def test_netflix_in_front_takes_what_netflix_does(self):
        title = "Netflix"
        self.assertEqual(control.pick_app("brave", "subtitles", title), "netflix")
        self.assertEqual(control.pick_app("youtube", "next", title), "netflix")
        self.assertEqual(control.pick_app("brave", "speed", "Something - YouTube"), "youtube")
        self.assertEqual(control.pick_app("brave", "reload", title), "brave")


# ---- I. Spotify's Liked Songs ----------------------------------------------------------------

class LikedSongsTest(unittest.TestCase):
    def test_liked_songs_is_the_library_not_a_search(self):
        t = make_tools()
        for q in ("Liked Songs", "my liked songs", "liked", "my favourite songs",
                  "saved songs"):
            self.assertEqual(t.plan("spotify_play", {"query": q, "kind": "playlist"}).label,
                             "♫  Spotify  ·  Liked Songs", q)
        for q in ("Like a Prayer", "Favorite", "Kesariya"):
            self.assertNotIn("Liked Songs", t.plan("spotify_play", {"query": q}).label, q)
        plan = t.plan("spotify_play", {"query": "Liked Songs", "kind": "playlist"})
        with mock.patch.object(spotify, "play_liked", return_value="playing") as liked:
            self.assertIsNone(plan.run())
        liked.assert_called_once()

    def test_play_liked_presses_the_pages_button(self):
        import uiautomation as auto
        bar = SimpleNamespace(ControlTypeName="ButtonControl", Name="Play",
                              GetInvokePattern=mock.Mock())
        page = SimpleNamespace(ControlTypeName="ButtonControl", Name="Play Liked Songs",
                               GetInvokePattern=mock.Mock())
        with mock.patch.object(spotify, "_open_window", return_value="win"), \
                mock.patch.object(spotify, "_spotify_window", return_value="win"), \
                mock.patch.object(spotify, "_bring_to_front"), \
                mock.patch.object(spotify.os, "startfile") as start, \
                mock.patch.object(spotify.time, "sleep"), \
                mock.patch.object(auto, "WalkControl", return_value=[(bar, 1), (page, 2)]):
            self.assertEqual(spotify.play_liked(), "playing")
        start.assert_called_once_with("spotify:collection:tracks")
        page.GetInvokePattern.assert_called_once()
        bar.GetInvokePattern.assert_not_called()

    def test_already_playing_is_left_alone(self):
        import uiautomation as auto
        page = SimpleNamespace(ControlTypeName="ButtonControl", Name="Pause Liked Songs",
                               GetInvokePattern=mock.Mock())
        with mock.patch.object(spotify, "_open_window", return_value="win"), \
                mock.patch.object(spotify, "_spotify_window", return_value="win"), \
                mock.patch.object(spotify, "_bring_to_front"), \
                mock.patch.object(spotify.os, "startfile"), \
                mock.patch.object(spotify.time, "sleep"), \
                mock.patch.object(auto, "WalkControl", return_value=[(page, 1)]):
            self.assertEqual(spotify.play_liked(), "already playing")
        page.GetInvokePattern.assert_not_called()


# ---- review: the pause fallback in _media ----------------------------------------------------

SPOTIFY_PAUSED = Session("Spotify.exe", "Paused", "Tum Hi Ho", "Arijit Singh")
YOUTUBE_ON = Session("Brave", "Playing", "SIDEMEN MAFIA IS BACK")
OTHER_PLAYER = Session("Microsoft.ZuneVideo_8wekyb3d8bbwe!Microsoft.Media.Player", "Paused",
                       "Holiday clip")


class PauseFallbackTest(unittest.TestCase):
    def pause(self, sessions, app, player_sound=False, fake=None):
        fake = fake or FakeSessions(sessions)
        t = make_tools()
        # Brave's real tabs are never read in tests (no tab makes sound here).
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(browser, "brave_tabs", return_value=[]), \
                mock.patch.object(control, "player_playing", return_value=player_sound), \
                mock.patch.object(control, "player_play_pause", return_value=None) as pp:
            plan = t.plan("media", {"action": "pause", "app": app})
            out = plan.run()
        return plan, out, fake, pp

    def test_pause_the_song_never_pauses_the_video(self):
        for app in ("song", "music", "gaana", "spotify"):
            _, out, fake, _ = self.pause([SPOTIFY_PAUSED, YOUTUBE_ON], app)
            self.assertEqual(fake.done, [], app)
            self.assertIn("isn't playing", out)
        _, out, fake, _ = self.pause([YOUTUBE_ON], "song")     # Spotify not even open
        self.assertEqual(fake.done, [])

    def test_pause_vlc_uses_the_players_own_key(self):
        plan, out, fake, pp = self.pause([OTHER_PLAYER, YOUTUBE_ON], "vlc", player_sound=True)
        self.assertEqual(plan.label, "Pause  ·  Video player")
        pp.assert_called_once_with("pause")
        self.assertEqual(fake.done, [])
        _, out, fake, pp = self.pause([OTHER_PLAYER, YOUTUBE_ON], "vlc", player_sound=False)
        pp.assert_not_called()
        self.assertEqual(fake.done, [])                        # never the browser's video
        self.assertIn("isn't playing", out)

    def test_the_video_fallback_still_works(self):
        _, out, fake, _ = self.pause([YOUTUBE_ON, SPOTIFY_PAUSED], "netflix")
        self.assertEqual(fake.done, [("pause", YOUTUBE_ON.label())])
        self.assertIsNone(out)

    def test_sessions_are_read_once(self):
        fake = FakeSessions([YOUTUBE_ON, SPOTIFY_PAUSED], fail_after=1)
        _, out, fake, _ = self.pause(None, "netflix", fake=fake)
        self.assertEqual(fake.done, [("pause", YOUTUBE_ON.label())])
        # Once to choose; since 25 Dec 2026 once more after the pause, to see that it paused (that
        # look fails here, and a look that fails claims nothing).
        self.assertEqual(fake.calls, 2)
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
