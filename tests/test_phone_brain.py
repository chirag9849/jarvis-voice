"""Sharing from his phone into Second Brain (jarvis/phone_brain + telegram_link). A made-up
vault in a temp folder, a fake network, a fake Telegram, no paid call. Second Brain's code is
copied to a temp folder first, so nothing of his is read from or written to but its source."""
import io
import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from jarvis import telegram_link as tg
from jarvis.phone_brain import bot, links, worker
from jarvis.phone_brain.classify import Item, classify, links_in
from jarvis.phone_brain.inbox import Inbox
from jarvis.phone_brain.links import Blocked, NotOpened, Page, Unreachable
from jarvis.phone_brain.save import Again, Tools, file_type, save

from tests.test_telegram_link import TOKEN, FileApi, PhoneBase

REAL_SB = Path(os.environ.get("SECOND_BRAIN_HOME") or Path(__file__).resolve().parents[2] / "Second Brain")
HAVE_SB = (REAL_SB / "secondbrain" / "store.py").is_file()
PUBLIC = "93.184.216.34"
JPG = b"\xff\xd8\xff" + b"x" * 50
U = "https://example.com/a"
FWD = {"forward_origin": {"type": "user"}}
LONG = "word " * 80
STORY = "\n\n".join((
    "Paragraph one. When the central bank moves its rate, lenders follow within weeks, and home loans "
    "feel it first because most of them float.",
    "Savers see the change much later. Deposits are repriced only when they mature, so a cut helps "
    "borrowers long before it hurts anyone with money in a fixed account.",
    "Bond prices move the other way. A fund full of old ten-year paper gains when yields drop, which is "
    "why insurers cheer quietly at every dovish speech."))
PHOTO = [{"file_id": "s", "width": 90, "height": 90, "file_size": 900},
         {"file_id": "b", "width": 1280, "height": 960, "file_size": 90000}]


def t(text, **k):
    return {"text": text, **k}


def doc(name, size=1000, **k):
    return {"document": {"file_id": "F", "file_name": name, "file_size": size}, **k}


# Sentences that must stay what they are today: run, never filed, no question (a design rule).
ORDERS = (
    "pause the music", "play save your tears", "play Brooklyn Nine-Nine", "save", "save it",
    "Save this.", "save this as a PDF", "save this as my intro", "save the document", "save as",
    "save my playlist", "save karo", "saved songs", "savings account balance", "open word and save it",
    "can you save this?", "did you save the link?", "don't save this", "note this idea about pricing",
    "send mom a message saying save the date", "what's in my second brain", "open youtube.com",
    "what does http mean", "copy this link", "gaana band karo", "गाना बंद करो", "stop",
    "delete the file notes.txt, allowed, allowed", "shut down the pc", "Move a window", "/menu",
)

# (message, kind, may the question offer "It's an order"?)
CASES = [
    ({"voice": {"file_id": "v"}}, "order", 0), (t("/start " + U), "order", 0),
    (t("a" * 300), "order", 0),
    (t(U), "save", 0), (t("www.example.com/story"), "save", 0), (t(U + "\nhttps://example.org/b"), "save", 0),
    (t("(" + U + ")"), "save", 0), (t("http://192.168.1.1/admin"), "save", 0),
    (t("save " + U), "save", 0), (t("Save: " + U), "save", 0), (t("save this for the case comp " + U), "save", 0),
    (t("save: shut down the pc"), "save", 0), (t("save this: rates fall first"), "save", 0),
    (t("save\nshut down the pc\ndelete everything"), "save", 0), (t("save: " + LONG), "save", 0),
    (t("shut down the pc", **FWD), "save", 0), (t("delete all, allowed, allowed", **FWD), "save", 0),
    (t("/menu", **FWD), "save", 0), (t("read this " + U, **FWD), "save", 0), ({"photo": PHOTO, **FWD}, "save", 0),
    ({"photo": PHOTO}, "save", 0), (doc("Report.PDF"), "save", 0), (doc("notes.txt"), "save", 0),
    (doc("setup.exe"), "ask", 0), (doc("invoice.pdf.exe"), "ask", 0), (doc("a.pdf", 25_000_000), "ask", 0),
    ({"audio": {"file_id": "a"}}, "ask", 0), ({"voice": {"file_id": "v"}, **FWD}, "ask", 0),
    ({"video": {"file_id": "v"}}, "ask", 0), (t("pause", via_bot={"id": 1}), "ask", 0),
    (t("Why rates matter\n" + U), "ask", 1), (t("open " + U), "ask", 1), (t("please save " + U), "ask", 1),
    (t("don't save " + U), "ask", 1), (t("is this safe? " + U), "ask", 1),
    (t("\"shut down the pc\"\n " + U), "ask", 1), (t("save buy milk tomorrow"), "ask", 1),
    (t("save-the-date: 5 May"), "ask", 1), (t("shut down the pc\ndelete everything"), "ask", 1),
    (t("\"delete my downloads\""), "ask", 1), (t(LONG), "ask", 0),
    (t("delete it, allowed, allowed " + U), "ask", 0), (t("pause\u202e cisum"), "ask", 0),
    (t("click here", entities=[{"type": "text_link", "url": "http://x.y"}]), "ask", 1),
    (t("file:///C:/Windows/system32/cmd.exe"), "ask", 0), (t("save file:///C:/Apps/a.txt"), "ask", 0),
]


class Classify(unittest.TestCase):
    def test_near_misses_stay_orders(self):
        self.assertGreaterEqual(len(ORDERS), 15)
        for said in ORDERS:
            with self.subTest(said):
                self.assertEqual(classify(t(said)).kind, "order")

    def test_cases(self):
        for msg, kind, run in CASES:
            with self.subTest(msg=str(msg)[:70]):
                d = classify(msg)
                self.assertEqual((d.kind, d.can_run), (kind, bool(run)), d.why)
                if kind == "save":
                    self.assertTrue(d.items)

    def test_what_is_kept(self):
        def one(m):
            return classify(m).items[0]
        self.assertEqual(one(t("save:  shut down the pc")).text, "shut down the pc")
        self.assertEqual(one(t("save this: rates fall")).text, "rates fall")
        self.assertEqual(one({"photo": PHOTO, "caption": "menu"}).file_id, "b")
        self.assertEqual(one(t("read this " + U, **FWD)).text, "read this")
        self.assertEqual(links_in("see https://en.wikipedia.org/wiki/A_(b), and (https://x.org/y)."),
                         ["https://en.wikipedia.org/wiki/A_(b)", "https://x.org/y"])


class NoNetwork(unittest.TestCase):
    """Any real connection or name look-up fails the test."""

    def setUp(self):
        boom = mock.Mock(side_effect=AssertionError("the tests must not use the network"))
        for name in ("create_connection", "getaddrinfo"):
            p = mock.patch.object(socket, name, boom)
            p.start()
            self.addCleanup(p.stop)


class Links(NoNetwork):
    def test_addresses_never_fetched(self):
        for url in ("ftp://example.com/x", "file:///C:/Apps/a.txt", "javascript:alert(1)", "http://localhost/",
                    "http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/admin", "http://[::1]/",
                    "http://169.254.169.254/latest", "http://[::ffff:127.0.0.1]/", "http://2130706433/",
                    "http://0x7f.1/", "http://127.1/", "http://intranet/", "http://nas.local/",
                    "http://user:pw" + "@example.com/", "http://example.com:8080/", "http://100.64.0.1/",
                    "http://example.com\\@10.0.0.1/", "http://0.0.0.0/", "http://[64:ff9b::7f00:1]/",
                    "http://[2002:7f00:1::]/", "http://"):
            with self.subTest(url), self.assertRaises(Blocked):
                links.fetch(url, look_up=lambda h, p: [PUBLIC], get=self.fail)

    def test_a_name_that_leads_to_this_pc(self):
        for ips in (["127.0.0.1"], [PUBLIC, "192.168.1.1"], ["fe80::1%3"], []):
            with self.subTest(ips), self.assertRaises(Blocked):
                links.fetch("https://rebind.example.com/", look_up=lambda h, p: ips, get=self.fail)

    def test_redirects_are_checked_again(self):
        def go(to, allow=lambda u: True, ips=None):
            first = iter([(302, {"location": to}, b"")])
            return links.fetch("https://example.com/", allow=allow,
                               look_up=lambda h, p: (ips or {}).get(h, [PUBLIC]),
                               get=lambda *a: next(first, (200, {}, b"ok")))
        for bad in ("http://127.0.0.1/", "file:///C:/a", "http://192.168.0.1/", "//localhost/x"):
            with self.subTest(bad), self.assertRaises(Blocked):
                go(bad)
        with self.assertRaises(Blocked):
            go("https://evil.example.org/", ips={"evil.example.org": ["10.0.0.1"]})
        with self.assertRaises(NotOpened):
            go("https://example.com/logout", allow=lambda u: "logout" not in u)
        self.assertEqual(go("/next").url, "https://example.com/next")

    def test_endless_redirects_and_size(self):
        with self.assertRaises(Blocked):
            links.fetch("https://example.com/", look_up=lambda h, p: [PUBLIC],
                        get=lambda *a: (302, {"location": "/again"}, b""))
        with mock.patch.object(links, "MAX_BYTES", 1000), self.assertRaises(Blocked):
            links._unpacked(zlib.compress(b"0" * 100_000), "gzip")

        class Sock:
            sent = b""

            def sendall(s, b): s.sent += bytes(b)
            def makefile(s, *a, **k): return io.BytesIO(b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 100)
            def close(s): pass
        with mock.patch.object(socket, "create_connection", lambda addr, timeout: Sock()), \
                mock.patch.object(links, "MAX_BYTES", 10), self.assertRaises(Blocked):
            links._get("http", "example.com", PUBLIC, 80, "/a", time.monotonic() + 5)


class Temp(NoNetwork):
    def setUp(self):
        super().setUp()
        d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.vault = self.dir / "vault"


@unittest.skipUnless(HAVE_SB, "Second Brain's code isn't on this machine")
class Saving(Temp):
    @classmethod
    def setUpClass(cls):
        cls.code = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        shutil.copytree(REAL_SB / "secondbrain", Path(cls.code.name) / "secondbrain",
                        ignore=shutil.ignore_patterns("__pycache__", "*.bak*"))
        cls.env = mock.patch.dict(os.environ, {"SECOND_BRAIN_HOME": cls.code.name})
        cls.env.start()
        cls.path = list(sys.path)

    @classmethod
    def tearDownClass(cls):
        sys.path[:] = cls.path
        for name in [n for n in sys.modules if n == "secondbrain" or n.startswith("secondbrain.")]:
            del sys.modules[name]
        cls.env.stop()
        cls.code.cleanup()

    def tools(self, body=b"", ctype="text/html", url=None, **k):
        self.asked = []

        def summarise(title, text):
            self.asked.append(title)
            return {"title": title, "summary": "Rates drive what banks charge.",
                    "key_points": ["Banks follow the central bank."], "topic": "Economy and policy"}

        def fetch(u, allow):
            if not allow(u):
                raise NotOpened("not opened")
            return Page(url or u, 200, ctype, body or b"<html></html>")

        def read(u, fetcher):
            from secondbrain.reader import Article
            return Article(True, "fetched", u, "Why rates matter", STORY)
        return Tools(**{**dict(read_pdf=lambda d: STORY, read_picture=lambda d: "Paneer 240\nDal 180",
                               summarise=summarise, fetch=fetch, read_article=read,
                               topics=["Economy and policy"]), **k})

    def go(self, item, tools=None, **k):
        return save(item, self.vault, tools=tools or self.tools(), **k)

    def notes(self):
        return sorted(p.relative_to(self.vault).as_posix() for p in self.vault.rglob("*.md"))

    def test_link_saved_once(self):
        r = self.go(Item("link", "for class", "https://example.com/rates?utm_source=x"))
        self.assertEqual((r.status, r.say), ("saved", "Saved: Why rates matter"))
        raw = r.path.read_text(encoding="utf-8")
        for part in ("url: https://example.com/rates\n", "source: fetched", "Rates drive", "Sent with it: for class"):
            self.assertIn(part, raw)
        again = self.go(Item("link", "", "https://www.example.com/rates/"))
        self.assertEqual((again.status, len(self.notes())), ("duplicate", 1))

    def test_bank_sign_in_and_secret_pages_are_refused(self):
        for url in ("http://192.168.1.1/admin", "https://netbanking.hdfcbank.com/x", "https://example.com/login",
                    "https://example.com/reset-password/abc", "https://example.com/a?token=abc"):
            with self.subTest(url):
                self.assertEqual(self.go(Item("link", "", url)).status, "refused")

        def read(u, fetcher):
            from secondbrain.reader import Article
            return Article(True, "fetched", u, "Sign in to your account", STORY)
        self.assertEqual(self.go(Item("link", "", "https://example.com/x"),
                                 self.tools(read_article=read)).status, "refused")

        def keyed(u, fetcher):
            from secondbrain.reader import Article
            return Article(True, "fetched", u, "T", STORY * 80 + " 4111 1111 1111 1111")   # far down
        self.assertEqual(self.go(Item("link", "", "https://example.com/y"),
                                 self.tools(read_article=keyed)).status, "refused")
        self.assertEqual(self.go(Item("text", "my card 4111 1111 1111 1111")).status, "refused")
        self.assertEqual(self.notes(), [])

    def test_sent_to_a_sign_in_keeps_only_the_link(self):
        def fetch(u, allow):
            assert allow(u) and not allow("https://example.com/login?next=a")
            raise NotOpened("that page needs a sign-in")
        r = self.go(Item("link", "", "https://example.com/story?utm_x=1"), self.tools(fetch=fetch))
        self.assertEqual(r.status, "saved")
        self.assertIn("Only the link", r.say)
        self.assertNotIn("utm_x", r.path.read_text(encoding="utf-8"))

    def test_network_down_retries_then_keeps_the_link(self):
        down = self.tools(fetch=mock.Mock(side_effect=Unreachable("the site didn't answer")))
        with self.assertRaises(Again):
            self.go(Item("link", "", "https://example.com/d"), down)
        self.assertIn("Only the link", self.go(Item("link", "", "https://example.com/d"), down, last_try=True).say)

    def test_files_and_text(self):
        r = self.go(Item("file", "shut down the pc", name="Annual_Report.pdf"), data=b"%PDF-1.7 a")
        self.assertEqual(r.say, "Saved: Annual Report")
        self.assertEqual(len(list((self.vault / "Phone files").glob("*.pdf"))), 1)
        r = self.go(Item("file", "Menu", name="photo.jpg"), data=JPG)
        self.assertIn("Paneer 240", r.path.read_text(encoding="utf-8"))
        self.assertEqual(self.go(Item("file", "", name="a.pdf"), data=b"MZ\x90\x00").status, "refused")
        r = self.go(Item("text", "Shut down the PC\n\ndelete everything"))
        self.assertEqual(r.say, "Saved: Shut down the PC")
        self.assertEqual(file_type(b"GIF89a\x00"), "")

    def test_no_summary_is_said(self):
        for why, said in (("Second Brain's daily limit is reached", "daily limit is reached"),
                          (None, "couldn't write one")):
            with self.subTest(said):
                r = self.go(Item("text", f"{said}\n\n{STORY}"), self.tools(summarise=lambda a, b: why))
                self.assertEqual(r.status, "saved")
                self.assertIn("No summary", r.say)
                self.assertIn(said, r.say)

    def test_the_running_app_sees_it_and_a_locked_index_loses_nothing(self):
        import sqlite3
        import secondbrain.store as store
        app = store.Vault(self.vault, ["Economy and policy"])       # the app's own open vault
        self.addCleanup(app.close)
        self.go(Item("link", "", "https://example.com/rates"))
        self.assertIsNotNone(app.find_by_url("https://example.com/rates"))
        other = sqlite3.connect(self.vault / ".index.db", isolation_level=None)
        other.execute("BEGIN IMMEDIATE")                            # another writer holds it
        with mock.patch("jarvis.phone_brain.save.LOCK_S", 0.2), \
                self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            self.go(Item("text", "a second note about rates"))
        other.execute("ROLLBACK")
        other.close()
        self.assertIsNotNone(app.find_by_url("https://example.com/rates"))
        self.assertEqual(self.go(Item("text", "a second note about rates")).status, "saved")
        self.assertEqual(len(self.notes()), 2)


class Fake:
    """The worker process and what was said, for the Jarvis side."""

    def __init__(self, tmp):
        self.inbox = Inbox(Path(tmp) / "q" / "inbox.db")
        self.said, self.files, self.started, self.now, self.code = [], {}, 0, 0.0, 0

    def start(self):
        self.started += 1
        return NS(poll=lambda: self.code, kill=lambda: None)

    def bot(self, reply=None, download=None):
        return bot.PhoneToBrain(self.inbox, reply=reply or (lambda c, s, m: self.said.append((c, s, m))),
                                download=download or (lambda f: self.files[f]), start_worker=self.start,
                                clock=lambda: self.now)

    def taken(self):
        out = []
        while got := self.inbox.take():
            out.append(got[1])
        return out


class Worker(Temp):
    def test_a_worker_that_does_not_start_is_given_up_and_said(self):
        fake = Fake(self.dir)
        fake.code = 1
        b = fake.bot()
        b.take({"message_id": 1, "chat": {"id": 7}, "text": U})
        for _ in range(8):
            b.tick()
            fake.now += 200
        self.assertEqual(fake.started, 3)
        self.assertEqual([s for _, s, _ in fake.said], [bot.DIDNT_START])

    def test_command_gets_no_secrets(self):
        with mock.patch("jarvis.phone_brain.bot.subprocess.Popen") as popen, mock.patch.dict(
                "os.environ", {"JARVIS_TELEGRAM_TOKEN": "x", "ANTHROPIC_API_KEY": "y", "A_PASSWORD": "z"}):
            bot.worker_starter(Path("S"), Path("i.db"), Path("v"))()
        args, kw = popen.call_args
        self.assertEqual(args[0][1:], ["-m", "jarvis.phone_brain.worker", "i.db", "v"])
        self.assertFalse({"JARVIS_TELEGRAM_TOKEN", "ANTHROPIC_API_KEY", "A_PASSWORD"} & set(kw["env"]))
        self.assertNotIn("shell", kw)

    def test_one_worker_at_a_time(self):
        first = worker.only_one(self.dir / "w.lock", wait=0)
        self.assertIsNotNone(first)
        if sys.platform == "win32":
            self.assertIsNone(worker.only_one(self.dir / "w.lock", wait=0))
        first.close()
        worker.only_one(self.dir / "w.lock", wait=0).close()

    def test_missing_second_brain_is_off(self):
        for cfg in (None, {}, {"enabled": False, "dir": str(self.dir)}, {"enabled": True, "dir": str(self.dir)}):
            self.assertIsNone(bot.build(cfg, print, print))


class Phone(PhoneBase):
    """telegram_link with the Jarvis side of it: what reaches the hooks and what is queued."""

    def setUp(self):
        super().setUp()
        self.down = Path(self.tmp.name) / "Downloads"
        tg._x["downloads"] = lambda: self.down
        self.api.files = {"d": ("documents/a.pdf", b"PDF"), "l": ("photos/l.jpg", b"large")}
        self.fake = Fake(self.tmp.name)
        tg._st["brain"] = self.fake.bot(reply=tg._brain_reply, download=tg._brain_download)

    def send(self, text=None, date=None, chat=777, **parts):
        m = self.msg(text, chat=chat, date=date)
        self.n = getattr(self, "n", 0) + 1
        m["message"].update(message_id=self.n, **parts)
        tg.handle(m)
        return self.drained()

    def tap(self, data):
        tg.handle({"update_id": 9, "callback_query": {
            "id": "c", "data": data, "from": {"id": 777},
            "message": {"chat": {"id": 777, "type": "private"}}}})
        return [s for _, s in self.drained()]

    def buttons(self, out):
        return {b["text"]: b["callback_data"] for b in out[-1][1].markup["inline_keyboard"][0]}

    def test_a_shared_link_is_kept_and_never_run(self):
        self.assertEqual(self.send(U), [])
        self.assertEqual(self.send("shut down the pc", **FWD), [])
        self.assertEqual([i.kind for i in self.fake.taken()], ["link", "text"])
        self.assertEqual(self.hooks.commands, [])

    def test_a_plain_order_runs_as_before(self):
        self.send("save this as a PDF")
        self.send("pause the music")
        self.assertEqual([c for c, _ in self.hooks.commands], ["save this as a PDF", "pause the music"])
        self.assertEqual(self.fake.taken(), [])

    def test_words_and_a_link_ask_and_the_taps_work(self):
        out = self.send("open " + U)
        keys = self.buttons(out)
        self.assertEqual(list(keys), ["Save it", "It's an order", "Neither"])
        self.assertEqual(self.hooks.commands, [])
        self.tap(keys["It's an order"])
        self.assertEqual(self.hooks.commands, [("open " + U, "telegram")])
        self.tap(keys["It's an order"])                                # once only
        self.assertEqual(len(self.hooks.commands), 1)
        self.tap(self.buttons(self.send("open " + U))["Save it"])
        self.assertEqual([i.url for i in self.fake.taken()], [U])
        late = self.buttons(self.send("open " + U))
        tg._st["late_taps"] = True
        self.tap(late["It's an order"])
        self.assertEqual(len(self.hooks.commands), 1)
        self.assertEqual(tg._st["side"][-1][1]["text"], "That tap reached me too late. Send it again.")

    def test_a_photo_goes_to_downloads_and_offers_second_brain(self):
        out = self.send(photo=[{"file_id": "l"}])
        self.assertIn("Saved in Downloads\\Phone", out[0][1])
        self.assertEqual(self.fake.taken(), [])
        self.assertEqual(list(self.buttons(out)), ["Save to Second Brain"])
        self.tap(self.buttons(out)["Save to Second Brain"])
        self.fake.files["l"] = b"large"
        tg._st["brain"].tick()
        self.assertEqual([i.file_id for i in self.fake.taken()], ["l"])

    def test_caption_save_does_both(self):
        out = self.send(document={"file_id": "d", "file_name": "a.pdf"}, caption="save for class")
        self.assertEqual(out[0][1], "Saved in Downloads\\Phone: a.pdf\nSaving it to Second Brain too.")
        self.assertEqual((self.down / "Phone" / "a.pdf").read_bytes(), b"PDF")
        tg._st["brain"].tick()                  # downloads it (its own thread when running)
        (item,) = self.fake.taken()
        self.assertEqual((item.kind, item.text), ("file", "for class"))

    def test_other_files_and_forwarded_videos_as_before(self):
        out = self.send(document={"file_id": "d", "file_name": "a.docx"}, caption="shut down")
        self.assertIn("I don't run captions", out[0][1])
        self.assertIsNone(getattr(out[0][1], "markup", None))
        self.assertEqual([s for _, s in self.send(video={"file_id": "v"}, **FWD)], [tg.NOT_TYPED])
        self.assertEqual(self.hooks.commands, [])

    def test_late_shares_count_and_late_orders_do_not(self):
        old = self.now[0] - 3600
        self.assertEqual(self.send(U, date=old), [])
        self.assertEqual(self.send(document={"file_id": "d", "file_name": "a.pdf"}, caption="save", date=old), [])
        out = self.send("open " + U, date=old)
        self.assertEqual(list(self.buttons(out)), ["Save it", "Neither"])      # never "It's an order"
        tg._st["since"] = 0
        self.assertEqual([s for _, s in self.send("shut down the pc", date=old)], [tg.LATE])
        self.assertEqual(self.hooks.commands, [])
        tg._st["brain"].tick()                  # downloads the late "save" file
        self.assertEqual(sorted(i.kind for i in self.fake.taken()), ["file", "link"])

    def test_a_share_that_cannot_be_queued_is_said_and_never_run(self):
        with mock.patch.object(self.fake.inbox, "add", side_effect=OSError):
            self.assertEqual([s for _, s in self.send("save: shut down the pc")], ["I couldn't save that one."])
        self.assertEqual(self.hooks.commands, [])

    def test_only_his_chat(self):
        self.send(U, chat=666)
        self.assertEqual(self.fake.taken(), [])

    def test_off_or_no_second_brain_is_as_before(self):
        tg._st.pop("brain")
        self.send(U)
        self.assertEqual(self.hooks.commands, [(U, "telegram")])
        self.assertEqual([s for _, s in self.send("hello", **FWD)], [tg.NOT_TYPED])
        self.assertEqual([s for _, s in self.send(photo=[{"file_id": "l"}], caption="save")][0].split("\n")[1],
                         "I don't run captions: send a command as its own message.")
        self.assertNotIn("Second Brain", [s for _, s in self.send("/help")][0])
        build = mock.Mock(return_value=None)
        tg._x["brain"] = build
        with mock.patch.dict(tg._cfg, second_brain=False):
            self.assertIsNone(tg._make_brain(self.hooks))
        build.assert_not_called()
        self.assertIsNone(tg._make_brain(self.hooks))

    def test_start_takes_shares_from_the_backlog_and_runs_no_old_order(self):
        backlog = [{**self.msg("restart jarvis", date=self.now[0] - 30), "update_id": 5},
                   {**self.msg(U, date=self.now[0] - 3000), "update_id": 6},
                   {**self.msg(U, chat=666), "update_id": 7}]
        backlog[1]["message"]["message_id"] = 2
        calls = []

        class Api(FileApi):
            def call(api, method, params, timeout):
                if method == "getUpdates":
                    calls.append(dict(params))
                    if params["offset"] == 0 and params["timeout"] == 0:
                        return backlog
                    if params["offset"] == 8 and params["timeout"] == 0:
                        return []
                return super().call(method, params, timeout)
        tg.stop()
        tg._x["api"] = Api
        tg._x["brain"] = lambda cfg, reply, download: self.fake.bot(reply, download)
        self.assertTrue(tg.start(self.hooks))
        end = time.monotonic() + 3
        while not any(c["timeout"] for c in calls) and time.monotonic() < end:
            time.sleep(0.01)
        tg.stop()
        self.assertEqual(next(c for c in calls if c["timeout"])["offset"], 8)
        self.assertEqual([i.url for i in self.fake.taken()], [U])
        self.assertEqual(self.hooks.commands, [])


if __name__ == "__main__":
    unittest.main()
