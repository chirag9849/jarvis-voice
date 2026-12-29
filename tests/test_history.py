"""jarvis.history: the "where was I" logger and its questions. Fakes only: no real
windows, media, Brave, Claude or data/ files."""
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import history as h
from jarvis import tools
from jarvis.media import Session
from jarvis.memory import Memory

NOW = datetime(2026, 11, 20, 14, 0).timestamp()


def ts(day: int, hour: int, minute: int = 0) -> float:
    return datetime(2026, 11, day, hour, minute).timestamp()


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


class World:
    """Fake front window, Brave address, media sessions and file paths."""

    def __init__(self):
        self.win = {"hwnd": 1, "pid": 10, "exe": "explorer.exe", "title": "Program Manager"}
        self.urls = {}
        self.url_calls = 0
        self.sessions = []
        self.media_calls = 0
        self.paths = {}

    def front(self):
        return dict(self.win)

    def url(self, hwnd):
        self.url_calls += 1
        return self.urls.get(hwnd, "")

    def media(self):
        self.media_calls += 1
        return list(self.sessions)

    def path(self, pid, title):
        return self.paths.get(title, "")

    def show(self, exe, title, url="", hwnd=None):
        hwnd = hwnd or (abs(hash(title)) % 10000 + 2)
        self.win = {"hwnd": hwnd, "pid": 20, "exe": exe, "title": title}
        if url:
            self.urls[hwnd] = url


class FakeClient:
    def __init__(self, answer="2", fail=False):
        self.answer, self.fail, self.calls = answer, fail, []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("down")
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.answer)],
                               usage=SimpleNamespace(input_tokens=90, output_tokens=2))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(h, "FILE", Path(self.tmp.name) / "history.jsonl")
        p.start()
        self.addCleanup(p.stop)
        self.world = World()
        self.clock = Clock()
        self.charges = []
        self.opened = []
        self.files = []
        self.client = FakeClient()
        self.paused = False
        self.memory = Memory(path=Path(self.tmp.name) / "memory.json")
        self.named, self.asked = None, []        # the window's accessibility name; None: its title
        h.enable({}, memory=self.memory, name=self.name, front=self.world.front, url=self.world.url,
                 media=self.world.media, path=self.world.path, clock=self.clock,
                 client=self.client,
                 charge=lambda u, model, purpose: self.charges.append((model, purpose)),
                 paused=lambda api: self.paused,
                 open_url=lambda url, title: self.opened.append((url, title)),
                 open_file=lambda path: self.files.append(path))
        self.addCleanup(h.disable)

    def name(self, hwnd):
        self.asked.append(hwnd)
        return self.world.front()["title"] if self.named is None else self.named

    def lines(self):
        if not h.FILE.exists():
            return []
        return [json.loads(x) for x in h.FILE.read_text(encoding="utf-8").splitlines()]

    def write(self, rows):
        h.FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(h.FILE, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


class RecorderTest(Base):
    def test_secrets_in_an_address_are_not_saved(self):
        # Made-up values; key-shaped ones are split so secret scanners never flag this file.
        mixed = "a1B2c3D4e5F6g7H8" + "i9J0k1L2"
        key = "AI" + "zaSyA" + "x1" * 17
        for url, want in (
                ("a.com/p?id=7&token=abc&x=1#top", "a.com/p?id=7&token=hidden&x=1#top"),
                ("a.com/cb?code=99&state=ok", "a.com/cb?code=hidden&state=ok"),
                ("a.com/f?X-Amz-Signature=beef&part=2", "a.com/f?X-Amz-Signature=hidden&part=2"),
                ("a.com/?sessionId=5&PHPSESSID=6", "a.com/?sessionId=hidden&PHPSESSID=hidden"),
                ("a.com/#access_token=q&type=b", "a.com/#access_token=hidden&type=b"),
                (f"a.com/?blob={mixed}&page=2", "a.com/?blob=hidden&page=2"),
                (f"a.com/?q={key}", "a.com/?q=hidden"), (f"a.com/k/{key}/x", "a.com/k/hidden/x"),
                ("a.com/go?next=https%3A%2F%2Fb.com%2F%3Ftoken%3Dabc",
                 "a.com/go?next=https%3A%2F%2Fb.com%2F%3Ftoken%3Dhidden")):
            with self.subTest(url=url):
                self.assertEqual(h.safe_url(url), want)
        made_up = "sk-" + "madeupmadeup" + "1a2b3c4d"
        uid = "0a1b2c3d-1111-4222-8333-0a1b2c3d4e5f"
        for url, want in ((f"google.com/search?q={made_up}", "google.com/search?q=hidden"),
                          (f"onedrive.live.com/?resid=1A2B%21106&authkey=%21{mixed}",
                           "onedrive.live.com/?resid=1A2B%21106&authkey=hidden"),
                          (f"a.com/join?invite={uid}", "a.com/join?invite=hidden")):
            with self.subTest(url=url):
                self.assertEqual(h.safe_url(url), want)
        for url in ("google.com/search?q=rtx4070ti+vs+rx7800xt+16gb", "google.com/search?q=rtx4070ti%20vs%20rx7800xt",
                    "google.com/search?q=wh1000xm4vswh1000xm5vsqc45", "amazon.in/s?k=rtx4070ti-rx7800xt-16gb-ddr5",
                    "youtube.com/results?search_query=rtx4070ti+vs+rx7800xt", "yelp.com/s?find_desc=mp3+mp4+h264+x265+4k60",
                    f"x.sharepoint.com/_layouts/15/Doc.aspx?sourcedoc=%7B{uid.upper()}%7D&file=Q3report2026v2final4.xlsx",
                    f"onedrive.live.com/edit?resid=1A2B3C4D5E6F7A8B%21106&cid=1a2b3c4d5e6f7a8b9c0d",
                    f"notion.so/Notes?p=1a2b3c4d5e6f7a8b9c0d1a2b3c4d5e6f&v=9c8b7a6d5e4f3a2b1c0d9e8f7a6b5c4d",
                    "google.com/maps/search/?api=1&query=12.97,77.59&query_place_id=ChIJ1a2B3c4D5e6F7g8H9",
                    "flipkart.com/x/p/itm1?pid=MOB1A2B3C4D5E6F7G8H9", "docs.google.com/spreadsheets/d/x/edit?gid=0#gid=0",
                    "youtube.com/watch?v=dQw4w9WgXcQ&list=PL" + mixed + "&t=42s",
                    "drive.google.com/open?id=" + mixed, "google.com/search?q=best+10+films+of+2026+and+5+more",
                    "shop.in/s?sort_key=price&country_code=IN&keyword=tea&author=me", "doc.rust-lang.org/book/ch04",
                    "a.com/go?next=https%3A%2F%2Fb.com%2F%3Fpage%3D2", "a.com/?slug=top-10-films-2026-and-5-more"):
            with self.subTest(url=url):
                self.assertEqual(h.safe_url(url), url)
        self.world.show("brave.exe", "A page - Brave", "a.com/p?id=7&api_key=abc")
        h.Recorder().step()
        self.assertEqual(self.lines()[-1]["url"], "a.com/p?id=7&api_key=hidden")

    def test_writes_only_on_change(self):
        r = h.Recorder()
        self.world.show("brave.exe", "Cats compilation - YouTube - Brave",
                        "youtube.com/watch?v=abc", hwnd=5)
        r.step()
        r.step()
        self.clock.t += 2
        r.step()
        self.assertEqual(len(self.lines()), 1)
        self.assertEqual(self.lines()[0]["title"], "Cats compilation - YouTube")
        self.assertEqual(self.lines()[0]["url"], "youtube.com/watch?v=abc")
        self.assertEqual(self.world.url_calls, 1)      # the address only on a change
        self.world.show("vlc.exe", "Movie.mkv - VLC media player")
        self.world.paths["Movie.mkv - VLC media player"] = r"E:\Movies\Movie.mkv"
        r.step()
        last = self.lines()[-1]
        self.assertEqual((last["app"], last["title"], last["path"]),
                         ("vlc.exe", "Movie.mkv", r"E:\Movies\Movie.mkv"))
        self.assertEqual(self.world.url_calls, 1)      # VLC: no address read

    def test_private_never_written(self):
        r = h.Recorder()
        cases = [("whatsapp.exe", "WhatsApp", ""),
                 ("brave.exe", "(3) WhatsApp - Brave", "web.whatsapp.com"),
                 ("brave.exe", "Inbox (12) - me@example.com - Gmail - Brave", "mail.google.com"),
                 ("olk.exe", "Outlook", ""),
                 ("brave.exe", "HDFC Bank NetBanking - Brave", "netbanking.hdfcbank.com"),
                 ("brave.exe", "Pay securely - Brave", "razorpay.com/checkout"),
                 ("brave.exe", "Some page - Brave", "secret-shop.com/payments/card"),
                 ("1password.exe", "1Password", ""),
                 ("brave.exe", "New Private Tab - Brave (Private)", ""),
                 ("chrome.exe", "Docs - Google Chrome (Incognito)", ""),
                 ("pythonw.exe", "Jarvis Phrase Training", ""),
                 ("lockapp.exe", "Windows Default Lock Screen", "")]
        for i, (exe, title, url) in enumerate(cases):
            self.world.show(exe, title, url, hwnd=100 + i)
            r.step()
            self.clock.t += 2
        self.assertEqual(self.lines(), [])
        self.assertFalse(h.FILE.exists() and h.FILE.read_text())

    def test_private_by_its_accessibility_name_only(self):
        r = h.Recorder()
        for self.named in ("Clinic - Google Chrome (Incognito)", "Clinic - Brave (Private)", "Clinic - Chrome (Inkognito)", ""):
            for exe in ("chrome.exe", "vivaldi.exe"):
                self.world.show(exe, f"Clinic {self.named and len(self.named)} - Google Chrome", "https://clinic.example/a")
                r.step()
        self.assertEqual(self.lines(), [])
        self.named = None
        self.world.show("chrome.exe", "Clinic - Google Chrome", "https://clinic.example/a")
        self.asked.clear()
        for _ in range(5):
            r.step()
        self.assertEqual(len(self.lines()), 1)
        self.assertEqual(len(self.asked), 1)             # read when the window changed, not at every look

    def test_private_page_read_after_address(self):
        # The title looks harmless; the address says bank: nothing written.
        r = h.Recorder()
        self.world.show("brave.exe", "Welcome - Brave", "onlinesbi.sbi/login", hwnd=7)
        r.step()
        self.assertEqual(self.lines(), [])

    def test_media_lines_on_change(self):
        r = h.Recorder()
        self.world.sessions = [Session("Spotify.exe", "Playing", "Somebody", "Gotye")]
        r.step()
        r.step()
        self.world.sessions = [Session("Spotify.exe", "Paused", "Somebody", "Gotye")]
        r.step()
        self.world.sessions = [Session("Brave", "Playing", "WhatsApp voice note", "")]
        r.step()
        media = [x for x in self.lines() if x["kind"] == "media"]
        self.assertEqual([(m["title"], m["status"]) for m in media],
                         [("Somebody", "Playing"), ("Somebody", "Paused")])

    def test_media_failure_backs_off(self):
        r = h.Recorder()
        self.world.media = mock.Mock(side_effect=RuntimeError("helper gone"))
        h._ex["media"] = self.world.media
        r.step()
        r.step()
        self.assertEqual(self.world.media.call_count, 1)
        self.clock.t += 31
        r.step()
        self.assertEqual(self.world.media.call_count, 2)

    def test_skip_shell_titles(self):
        r = h.Recorder()
        self.world.show("explorer.exe", "")
        r.step()
        self.world.show("explorer.exe", "Program Manager")
        r.step()
        self.assertEqual(self.lines(), [])


class RotationTest(Base):
    def test_rotate_drops_old_lines(self):
        self.write([{"t": NOW - 40 * 86400, "kind": "window", "title": "old"},
                    {"t": NOW - 29 * 86400, "kind": "window", "title": "kept"},
                    {"t": NOW - 60, "kind": "window", "title": "new"}])
        self.assertEqual(h.rotate(NOW), 1)
        self.assertEqual([x["title"] for x in self.lines()], ["kept", "new"])

    def test_rotate_once_a_day(self):
        r = h.Recorder()
        with mock.patch.object(h, "rotate") as rot:
            r.step()
            self.clock.t += 3600
            r.step()
            self.assertEqual(rot.call_count, 1)
            self.clock.t = ts(21, 0, 5)
            r.step()
            self.assertEqual(rot.call_count, 2)

    def test_size_cap(self):
        h._cfg["max_mb"] = 0.001                        # ~1 KB
        for i in range(40):
            h._write({"kind": "window", "app": "brave.exe", "title": f"page {i:02d} " + "x" * 20},
                     NOW + i)
        self.assertLess(h.FILE.stat().st_size, 1100)
        titles = [x["title"] for x in self.lines()]
        self.assertTrue(titles[-1].startswith("page 39"))
        self.assertFalse(any(t.startswith("page 00") for t in titles))


class TimeWordsTest(unittest.TestCase):
    def rng(self, w):
        a, b = h.time_range(w, NOW)
        return datetime.fromtimestamp(a), datetime.fromtimestamp(b)

    def test_ranges(self):
        self.assertEqual(self.rng("last night"),
                         (datetime(2026, 11, 19, 19), datetime(2026, 11, 20, 3)))
        self.assertEqual(self.rng("kal raat"), self.rng("last night"))
        self.assertEqual(self.rng("this morning"),
                         (datetime(2026, 11, 20, 5), datetime(2026, 11, 20, 12)))
        self.assertEqual(self.rng("yesterday afternoon"),
                         (datetime(2026, 11, 19, 12), datetime(2026, 11, 19, 17)))
        self.assertEqual(self.rng("earlier today"),
                         (datetime(2026, 11, 20, 0), datetime(2026, 11, 20, 14)))
        self.assertEqual(self.rng("before lunch"),
                         (datetime(2026, 11, 20, 5), datetime(2026, 11, 20, 13)))
        a, b = self.rng("an hour ago")
        self.assertEqual((a, b), (datetime(2026, 11, 20, 12, 30), datetime(2026, 11, 20, 13, 30)))
        a, b = self.rng("2 hours ago")
        self.assertEqual((a, b), (datetime(2026, 11, 20, 11), datetime(2026, 11, 20, 13)))
        self.assertIsNone(h.time_range("", NOW))

    def test_this_morning_before_noon_ends_now(self):
        early = datetime(2026, 11, 20, 9, 30).timestamp()
        a, b = h.time_range("this morning", early)
        self.assertEqual(b, early)


class FindTest(Base):
    def setUp(self):
        super().setUp()
        self.write([
            {"t": ts(19, 21, 0), "kind": "window", "app": "brave.exe",
             "title": "Sidemen Among Us - YouTube", "url": "youtube.com/watch?v=s1"},
            {"t": ts(19, 21, 40), "kind": "window", "app": "brave.exe",
             "title": "Tesla Q3 results explained - Reuters", "url": "reuters.com/tesla-q3"},
            {"t": ts(19, 21, 45), "kind": "window", "app": "brave.exe",
             "title": "YouTube", "url": "youtube.com/"},
            {"t": ts(19, 22, 0), "kind": "window", "app": "brave.exe",
             "title": "Netflix", "url": "netflix.com/watch/8123"},
            {"t": ts(19, 23, 30), "kind": "window", "app": "explorer.exe", "title": "Downloads"},
            {"t": ts(20, 9, 0), "kind": "window", "app": "acrord32.exe",
             "title": "Annual report.pdf", "path": r"E:\Docs\Annual report.pdf"},
            {"t": ts(20, 9, 40), "kind": "window", "app": "brave.exe",
             "title": "Rust ownership guide", "url": "doc.rust-lang.org/book/ch04"},
            {"t": ts(20, 10, 0), "kind": "window", "app": "code.exe", "title": "main.py"},
            {"t": ts(20, 11, 0), "kind": "media", "app": "Spotify.exe", "title": "Somebody",
             "artist": "Gotye", "status": "Playing"},
            {"t": ts(20, 11, 10), "kind": "media", "app": "Spotify.exe", "title": "Somebody",
             "artist": "Gotye", "status": "Paused"},
        ])

    def test_video_last_night(self):
        c = h.find({"kind": "video", "when": "last night"}, NOW)
        titles = [x["title"] for x in c]
        self.assertEqual(set(titles), {"Sidemen Among Us - YouTube"})  # "Netflix" is generic

    def test_pdf_this_morning(self):
        c = h.find({"kind": "pdf", "when": "this morning"}, NOW)
        self.assertEqual(c[0]["path"], r"E:\Docs\Annual report.pdf")

    def test_keyword_article(self):
        c = h.find({"kind": "article", "about": "tesla"}, NOW)
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["url"], "reuters.com/tesla-q3")
        self.assertEqual(h.find({"kind": "article", "about": "bitcoin"}, NOW), [])

    def test_reading_excludes_videos_and_apps(self):
        c = h.find({"doing": "reading", "when": "this morning"}, NOW)
        self.assertEqual(set([x["title"] for x in c][:2]),
                         {"Rust ownership guide", "Annual report.pdf"})
        self.assertNotIn("main.py", [x["title"] for x in c])

    def test_song(self):
        c = h.find({"doing": "listening", "when": "earlier today"}, NOW)
        self.assertEqual((c[0]["title"], c[0]["artist"]), ("Somebody", "Gotye"))

    def test_longer_visit_ranks_higher(self):
        self.write([
            {"t": ts(20, 12, 0), "kind": "window", "app": "brave.exe",
             "title": "Short read", "url": "a.com/1"},
            {"t": ts(20, 12, 0, ) + 20, "kind": "window", "app": "brave.exe",
             "title": "Long read", "url": "b.com/2"},
            {"t": ts(20, 12, 30), "kind": "window", "app": "code.exe", "title": "x.py"}])
        c = h.find({"kind": "page", "when": "2 hours ago"}, NOW)
        self.assertEqual(c[0]["title"], "Long read")

    def test_open_reopens_url_in_brave(self):
        out = h.answer_recall({"mode": "open", "kind": "video", "when": "last night"})
        self.assertEqual(self.opened, [("youtube.com/watch?v=s1", "Sidemen Among Us")])
        self.assertIn("Opened Sidemen Among Us", out)
        self.assertEqual(self.client.calls, [])          # one fit: no Claude

    def test_open_file(self):
        h.answer_recall({"mode": "open", "kind": "pdf", "when": "this morning"})
        self.assertEqual(self.files, [r"E:\Docs\Annual report.pdf"])

    def test_what_answers_in_box(self):
        out = h.answer_recall({"mode": "what", "doing": "watching", "when": "last night"})
        self.assertTrue(out.startswith("You were watching Sidemen Among Us"), out)
        self.assertIn("yesterday at 21:00", out)
        self.assertEqual(self.opened, [])

    def test_nothing(self):
        out = h.answer_recall({"mode": "what", "kind": "video", "when": "this morning"})
        self.assertEqual(out, h.NOTHING)
        out = h.answer_recall({"mode": "open", "kind": "video", "about": "cooking"})
        self.assertIsInstance(out, tools.Failed)
        self.assertEqual(self.opened, [])

    def test_last_watched(self):
        c = h.last_watched(NOW)
        self.assertEqual(c["url"], "youtube.com/watch?v=s1")


class PickTest(Base):
    def setUp(self):
        super().setUp()
        self.write([
            {"t": ts(19, 21, 0), "kind": "window", "app": "brave.exe",
             "title": "Cooking pasta - YouTube", "url": "youtube.com/watch?v=p1"},
            {"t": ts(19, 21, 10), "kind": "window", "app": "brave.exe",
             "title": "Cooking rice - YouTube", "url": "youtube.com/watch?v=r1"},
            {"t": ts(19, 21, 20), "kind": "window", "app": "code.exe", "title": "x.py"}])

    def test_claude_picks_and_is_charged(self):
        out = h.answer_recall({"mode": "open", "kind": "video", "when": "last night",
                               "keywords": "cooking"}, "open the cooking video from last night")
        self.assertEqual(len(self.client.calls), 1)
        prompt = self.client.calls[0]["messages"][0]["content"]
        self.assertIn("Cooking pasta", prompt)
        self.assertNotIn("youtube.com/watch", prompt)       # titles only, no addresses
        self.assertEqual(self.charges, [("claude-haiku-5-5", "history pick")])
        # Claude said 2: the second of the ranked list was opened.
        ranked = h.find({"kind": "video", "when": "last night", "keywords": "cooking"}, NOW)
        self.assertEqual(self.opened[0][0], ranked[1]["url"])
        self.assertIn("Opened", out)

    def test_paused_or_failing_claude_uses_top(self):
        self.paused = True
        h.answer_recall({"mode": "open", "kind": "video", "when": "last night"})
        self.assertEqual(self.client.calls, [])
        self.paused = False
        self.client.fail = True
        self.assertEqual(h.pick("x", h.find({"kind": "video"}, NOW), NOW), 0)
        self.assertEqual(self.charges, [])

    def test_bad_answer(self):
        self.client.answer = "I think the pasta one"
        self.assertEqual(h.pick("x", h.find({"kind": "video"}, NOW), NOW), 0)
        self.client.answer = "9"
        self.assertEqual(h.pick("x", h.find({"kind": "video"}, NOW), NOW), 0)


class MemoryAboutTest(Base):
    def setUp(self):
        super().setUp()
        d = self.memory.data
        d["facts"] = ["Mom's birthday is 3 March", "I work at Deloitte"]
        d["contacts"] = {"Mom": "+91 98000 00000", "Rohan": "+91 99000 00000"}
        d["places"] = {"office": r"E:\Work"}
        d["rules"] = ["When I say movie mode, dim the lights"]
        d["names"] = [{"name": "Think School", "kind": "youtube"}]

    def test_lists_exactly(self):
        out = h.remember_about("mom")
        self.assertIn("Mom's birthday is 3 March", out)
        self.assertIn("Mom = +91 98000 00000", out)
        self.assertNotIn("Rohan", out)
        self.assertNotIn("Deloitte", out)

    def test_nothing(self):
        self.assertEqual(h.remember_about("bitcoin"), "I have nothing saved about bitcoin.")

    def test_everything(self):
        out = h.remember_about("me")
        for x in ("Deloitte", "Rohan", "office", "movie mode", "Think School"):
            self.assertIn(x, out)

    def test_plan(self):
        p = h.plan("memory_about", {"about": "office"})
        self.assertEqual(p.run(), r"Places: office = E:\Work.")
        self.assertIsNone(h.plan("song_id", {}))


class MatchTest(unittest.TestCase):
    POS = {
        "open the video I was watching last night": ("open", "video", "last night"),
        "reopen the PDF from this morning": ("open", "pdf", "this morning"),
        "what was I reading yesterday afternoon": ("what", "", "yesterday afternoon"),
        "what was that article about Tesla": ("what", "article", ""),
        "go back to the page I had open before lunch": ("open", "page", "before lunch"),
        "Hey Jarvis, what was I watching an hour ago?": ("what", "", "an hour ago"),
        "what did I watch last night": ("what", "", "last night"),
        "play the song I was listening to this morning": ("open", "song", "this morning"),
        "take me back to the site I was on earlier": ("open", "site", "earlier"),
        "kal raat main kya dekh raha tha": ("what", "", "kal raat"),
        "wo video kholo jo main kal raat dekh raha tha": ("open", "video", "kal raat"),
    }
    NEG = ["open the video", "play that song", "what was I doing",
           "he said open the video I was watching", "open YouTube",
           "I need to reopen the pdf from this morning later",
           "what do you know about black holes", "the video I was watching last night was fun",
           "kal woh kya dekh raha tha", "open the last video", "reopen that",
           "what was the score", "go back", "what were they watching last night"]

    def test_positives(self):
        for said, (mode, kind, when) in self.POS.items():
            got = h.match(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got[0], "recall", said)
            self.assertEqual((got[1]["mode"], got[1]["kind"], got[1]["when"]),
                             (mode, kind, when), said)

    def test_keywords(self):
        self.assertEqual(h.match("what was that article about Tesla")[1]["about"], "tesla")

    def test_negatives(self):
        for said in self.NEG:
            self.assertIsNone(h.match(said), said)

    def test_memory_phrases(self):
        for said, x in [("what do you remember about Mom", "mom"),
                        ("what do you remember about me", "me"),
                        ("what have you saved about my office", "my office"),
                        ("tumhe Rohan ke baare mein kya yaad hai", "rohan"),
                        ("what do you know about me", "me"),
                        ("what do you remember", "")]:
            self.assertEqual(h.match(said), ("memory_about", {"about": x}), said)
        self.assertIsNone(h.match("I remember that movie"))
        self.assertIsNone(h.match("do you remember"))

    def test_alt_disagrees_on_open(self):
        self.assertIsNone(h.match("open the video I was watching last night",
                                  alt="open the window, it was hot last night"))
        self.assertIsNotNone(h.match("what was I reading yesterday afternoon",
                                     alt="what was I eating yesterday afternoon"))

    def test_commands_examples_match(self):
        for c in h.COMMANDS:
            for say in c["say"]:
                got = h.match(say)
                self.assertIsNotNone(got, say)
                self.assertEqual(got[0], c["action"], say)


class ThreadTest(Base):
    def test_start_stop(self):
        h._cfg["interval_s"] = 0.05
        self.assertTrue(h.start())
        self.assertFalse(h.start())                   # already running
        rec = h._rec
        time.sleep(0.2)
        t0 = time.monotonic()
        h.stop()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertIsNone(h._thread)
        self.assertGreater(rec.calls, 1)

    def test_off_does_nothing(self):
        h.disable()
        self.assertFalse(h.start())
        self.assertFalse(h.enabled())
        self.assertEqual(h.answer_recall({"mode": "what"}), h.OFF)


if __name__ == "__main__":
    unittest.main()
