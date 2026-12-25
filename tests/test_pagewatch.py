"""jarvis.pagewatch: "tell me when this page changes" (2026-12-25). Made-up pages, a fake request and
a fake clock; no network, browser, box or screen is touched."""
import gzip
import io
import json
import socket
import ssl
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import certifi

from jarvis import askpage, catalog, control_gate, extras, idlereplay, pagewatch as P, split, summarize as S

from test_extras_wiring import app_with_extras, decide  # noqa: E402

BODY = ("Placement office notice board for the batch of this year. Students must read every notice with care "
        "and reply to the office before the date given in each one.")


def page(*more, title="Notices", extra=""):
    lines = "".join(f"<p>{x}</p>" for x in (BODY, *more))
    return f"<html><head><title>{title}</title></head><body>{extra}{lines}</body></html>"


class Resp:
    def __init__(self, status=200, body="", headers=None):
        self.status, self.body = status, body.encode("utf-8")
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}

    def read1(self, size):
        if not hasattr(self, "left"):
            self.left = io.BytesIO(self.body)
        return self.left.read(size)

    def close(self):
        self.__dict__.pop("left", None)


URL = "https://college.example/notices"
PUBLIC, HOSTS = "93.184.216.34", {"router.example": "192.168.1.1", "sneaky.example": "127.0.0.1",
                                  "six.example": "::ffff:10.0.0.5"}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now, self.shown, self.asked, self.game = 1_798_200_000.0, [], [], False
        # The box: its owner while held (Jarvis.held_by), how long since he touched anything.
        self.held, self.idle, self.away, self.owners = None, 0.0, False, []
        self.web = {"https://college.example/robots.txt": Resp(404), URL: Resp(body=page("No list yet."))}
        self.front = {"exe": "brave.exe", "url": "college.example/notices", "title": "Notices"}
        def hold(text, owner=True, **kw):
            if self.held not in (None, owner):
                return
            self.held = owner
            self.owners.append(owner)
            self.shown.append(text)

        hooks = SimpleNamespace(
            app=SimpleNamespace(is_away=lambda: self.away, held_by=lambda: self.held), busy=lambda: False,
            is_gaming=lambda: self.game, show=lambda text, **kw: self.shown.append(text), show_until_input=hold)
        self.hooks = hooks
        for p in (mock.patch.object(P, "FILE", Path(tmp.name) / "pagewatch.json"),
                  mock.patch.object(P, "clock", lambda: self.now),
                  mock.patch.object(P, "_get", self.get),
                  mock.patch.object(P, "_resolve", self.resolve),
                  mock.patch.object(P, "_start"),                       # the test looks itself
                  mock.patch.object(S, "_front", lambda: dict(self.front)),
                  mock.patch.object(S, "_last_brave", lambda: None),
                  mock.patch.object(S.whichbrowser, "exe", lambda: "brave.exe"),
                  mock.patch("jarvis.chats._full_screen", lambda: False),
                  mock.patch.object(idlereplay, "idle_input_seconds", lambda: self.idle)):
            p.start()
            self.addCleanup(p.stop)
        P.enable({}, hooks=hooks)
        self.addCleanup(P.stop)

    def get(self, url, **kw):
        self.asked.append(url)
        self.assertNotIn("Cookie", kw["headers"])
        got = self.web.get(url)
        if got is None:
            raise ConnectionError("no such page")
        return got

    def resolve(self, host, port, *a):
        return [(2, 1, 6, "", (HOSTS.get(host, host if host[0].isdigit() else PUBLIC), port))]

    def say(self, text="watch this page"):
        got = P.match(text)
        self.assertIsNotNone(got, text)
        out = P.plan(*got).run()
        return getattr(out, "box", out)

    def later(self, *more, html=None):
        """The page as it is at the next check; what the box then shows."""
        if more or html:
            self.web[URL] = Resp(body=html or page(*more))
        self.now += P.EVERY_S * 5
        self.shown.clear()
        P.tick()
        return "\n".join(getattr(x, "box", x) for x in self.shown)


class Words(Base):
    CHANGE = ["tell me when this page changes", "Tell me when this page changes.", "watch this page",
              "Hey Jarvis, watch this page for me", "let me know if this web page is updated",
              "notify me when this page updates", "tell me when there's something new on this page",
              "keep an eye on this page", "watch this page for changes", "watch the current page for updates",
              "when this page changes, tell me"]
    WORD = {"watch this page for the word shortlist": "shortlist", "watch this page for shortlist": "shortlist",
            "tell me when the shortlist is up on this page": "shortlist",
            "tell me when results are declared on this page": "results",
            "let me know when the merit list appears on this page": "merit list",
            "tell me when the word interview shows up on this page": "interview",
            "tell me when this page says applications closed": "applications closed",
            "tell me when the new cut off is out on this page": "cut off"}
    LIST = ["what pages are you watching", "which pages are you watching", "what web pages are you watching now",
            "list the pages you're watching", "show watched pages"]
    STOP = ["stop watching this page", "stop watching that page please", "unwatch this page"]
    STOP_ALL = ["stop watching all pages", "stop watching all the pages", "stop watching the pages"]
    NOT = ["watch this movie", "watch this show", "watch this video", "watch the match", "watch the next episode",
           "watch this", "watch the page turner", "watch this page on youtube", "don't watch this page",
           "do not tell me when this page changes", "are you watching this page", "why are you watching this page",
           "has this page changed", "what changed on this page", "when does this page change",
           "does this page say shortlist", "I was watching this page yesterday", "tell me when this ends",
           "tell me when the download finishes", "tell me when the shortlist is up", "tell Rohan when this page changes",
           "tell me when this page loads", "tell me when this page has loaded", "tell me when this page is done loading",
           "tell me when this page changes and close it", "watch this page for 10 minutes", "stop watching",
           "stop watching this video", "close this page", "watch this page for errors and then close it",
           "how do I watch this page", "remind me to watch this page tomorrow", "tell me when it is up on this page",
           "send me a message when this page changes", "watch these pages", "summarize this page",
           "tell me if my name is on this page", "tell me when my name is on this page",
           "tell me if this page has changed", "tell me if the shortlist is on this page"]

    def test_words(self):
        for t in self.CHANGE:
            self.assertEqual(P.match(t), ("page_watch", {"do": "watch", "word": ""}), t)
        for t, w in self.WORD.items():
            self.assertEqual(P.match(t), ("page_watch", {"do": "watch", "word": w}), t)
        for do, some in (("list", self.LIST), ("stop", self.STOP), ("stop_all", self.STOP_ALL)):
            for t in some:
                self.assertEqual(P.match(t), ("page_watch", {"do": do}), t)
        for t in self.NOT:
            self.assertIsNone(P.match(t), t)

    def test_no_other_module_takes_the_words(self):
        with mock.patch.object(extras, "_on", True):
            for t in [*self.CHANGE, *self.WORD, *self.LIST, *self.STOP, *self.STOP_ALL]:
                got = extras.match(t, None)
                self.assertEqual(got and got[0], "page_watch", t)

    def test_two_hearings(self):
        self.assertIsNotNone(P.match("watch this page", "watch this pages"))
        self.assertIsNone(P.match("watch this page", "watch this movie"))
        self.assertIsNone(P.match("watch this page", "don't watch this page"))
        self.assertIs(P.match("stop watching this page", "watch this page"), False)

    def test_the_app_runs_it_without_claude(self):
        a, mod = app_with_extras()
        with mock.patch.object(extras, "_on", True):
            entry = decide(a, mod, "tell me when the shortlist is up on this page")
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "page_watch")
        self.assertNotIn("Notice", str(entry))                  # the log keeps no page text

    def test_a_question_about_the_page_stays_askpages(self):
        asked = [f"tell me when the {x} is on this page" for x in ("deadline", "exam", "interview", "last date")]
        with mock.patch.object(extras, "_on", True), mock.patch.object(askpage, "_on", True):
            for t in asked:
                self.assertIsNone(P.match(t), t)
                self.assertEqual(extras.match(t, None)[0], "ask_page", t)
            self.assertEqual(extras.match("tell me when the shortlist is up on this page", None)[0], "page_watch")

    def test_wired(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.pagewatch"], P.ACTIONS)
        self.assertIsNone(control_gate.tool("page_watch", {"do": "watch"}, feature=True))
        self.assertLess(extras.MODULES.index("pagewatch"), extras.MODULES.index("askpage"))
        app = SimpleNamespace(cfg={"commands": {}}, _extras_on=lambda: True, _local_lanes=lambda w: None)
        with mock.patch.object(extras, "_on", True):
            self.assertIsNone(split._local(app, "watch this page", None, None, True))


class Refused(Base):
    def no(self, why, url=None, resp=None, shown=None):
        if url:
            self.front["url"] = url
            if resp:
                self.web[url] = resp
        self.assertEqual(self.say(), shown or why)
        self.assertEqual(P._pages, [])

    def test_private_and_local_addresses_are_never_asked(self):
        for url, why in (("https://netbanking.hdfcbank.com/x", P.PRIVATE), ("https://mail.google.com/mail", P.PRIVATE),
                         ("https://web.whatsapp.com/", P.PRIVATE), ("https://shop.example/account/orders", P.PRIVATE),
                         ("https://portal.example/login", P.SIGN_IN), ("https://www.nseindia.com/reports", P.NSE),
                         ("https://nsearchives.nseindia.com./a", P.NSE), ("http://192.168.1.1/", P.LOCAL),
                         ("http://127.0.0.1:8000/", P.LOCAL), ("http://localhost/x", P.LOCAL),
                         ("http://router.example/", P.LOCAL), ("http://sneaky.example/", P.LOCAL),
                         ("http://six.example/", P.LOCAL), ("http://user:pw!@college.example/", P.NOTHING)):
            self.no(why, url)
        self.assertEqual(self.asked, [])

    def test_after_a_redirect_too(self):
        for to, why in (("http://192.168.0.10/admin", P.LOCAL), ("http://sneaky.example/", P.LOCAL),
                        ("https://www.nseindia.com/x", P.NSE), ("https://netbanking.hdfcbank.com/", P.PRIVATE),
                        ("/login?next=notices", P.SIGN_IN)):
            self.asked.clear()
            self.web[URL] = Resp(302, headers={"Location": to})
            self.assertEqual(self.say(), why, to)
            self.assertEqual(self.asked[-1], URL, to)           # the target itself was never asked
        self.assertEqual(P._pages, [])

    def test_robots(self):
        self.web["https://college.example/robots.txt"] = Resp(body="User-agent: *\nDisallow: /notices\n")
        self.no(P.ROBOTS)
        self.assertNotIn(URL, self.asked)
        P._robots.clear()
        self.web["https://college.example/robots.txt"] = Resp(503)
        self.no(P.NO_ROBOTS)
        rules = P._rules("User-agent: a\nUser-agent: *\nDisallow: /p*.html$\nDisallow: /d\nAllow: /d/open\n")
        for path, ok in (("/page.html", False), ("/page.htmlx", True), ("/d/x", False), ("/d/open/1", True)):
            self.assertEqual(P._robots_allows(rules, path), ok, path)

    def test_sign_in_script_and_refusal(self):
        self.web[URL] = Resp(body='<html><body><div id="root"></div><script src="a.js"></script></body></html>')
        self.no(P.NO_TEXT)
        self.web[URL] = Resp(body=page(extra='<form><input type="password"></form>'))
        self.no(P.SIGN_IN)
        self.web[URL] = Resp(401)
        self.no(P.SIGN_IN)
        self.web[URL] = Resp(403)
        self.assertIn("HTTP 403", self.say())
        self.web[URL] = Resp(body="x", headers={"Content-Type": "application/pdf"})
        self.no(P.NOT_PAGE)
        self.web[URL] = Resp(body="x" * (P.MAX_BYTES + 10))
        self.no(P.TOO_BIG)
        del self.web[URL]
        self.no(P.UNREACHED)

    def test_nothing_in_front_and_a_chat_app(self):
        self.front = {"exe": "code.exe", "url": "", "title": "x.py"}
        self.no(P.NOTHING)
        self.front = {"exe": "whatsapp.exe", "url": "", "title": "WhatsApp"}
        self.no(P.PRIVATE)


class Watching(Base):
    def test_one_note_for_a_change_and_none_for_ticking(self):
        def ticking(clock, ago, views, left, count, *more):
            return page("Server time: " + clock, "Updated " + ago + " ago", f"Visitors: {views}",
                        f"Closes: {left} days left", *more,
                        extra=f"<div><div><span>{count}</span></div><div>Hours</div></div>")

        self.web[URL] = Resp(body=ticking("10:15:02 AM", "3 min", 1200, 5, "02"))
        self.assertIn("Watching Notices (college.example)", self.say())
        self.assertEqual(self.later(html=ticking("11:47:59 AM", "2 hours", "1,388", 4, "01")), "")
        out = self.later(html=ticking("12:00:00 PM", "1 min", 1400, 4, "01", "Kotak interviews are on Monday."))
        self.assertEqual(out, "Page changed: Notices (college.example)\nNew: Kotak interviews are on Monday.")
        self.assertEqual(self.later(), "")                      # told once
        self.assertEqual(len(P._pages), 1)                      # and watched on

    def test_a_turning_banner_and_a_removal(self):
        self.web[URL] = Resp(body=page("Banner one is here.", "Job A is open."))
        self.say()
        self.assertIn("Banner two", self.later("Banner two is here.", "Job A is open."))
        self.assertEqual(self.later("Banner one is here.", "Job A is open."), "")
        self.assertIn("taken off", self.later("Banner one is here."))

    def test_the_word(self):
        self.assertIn('when "shortlist" appears on it', self.say("watch this page for the word shortlist"))
        self.assertEqual(self.later("No list yet.", "Fees are due on Friday."), "")
        out = self.later("Shortlisted students for Kotak are below.")
        self.assertEqual(out, '"shortlist" is now on Notices (college.example).\n'
                              "Shortlisted students for Kotak are below.\nI've stopped watching it.")
        self.assertEqual(P._pages, [])

    def test_a_word_that_is_there_already(self):
        self.web[URL] = Resp(body=page("The shortlist will be out soon."))
        self.assertIn("on it already", self.say("tell me when the shortlist is up on this page"))
        self.assertEqual(self.later("The shortlist will be out soon.", "Bring your card."), "")
        self.assertIn("Shortlist for round one", self.later("Shortlist for round one is out."))

    def test_the_list_survives_a_restart(self):
        self.say("watch this page for shortlist")
        P.stop()
        self.assertEqual(P._pages, [])
        P.enable({}, hooks=self.hooks)
        self.assertEqual(self.say("what pages are you watching"),
                         'Watching 1 page:\n1. Notices (college.example), for "shortlist", 14 days left')
        P.start(self.hooks)
        self.assertGreater(P._pages[0]["next"], self.now)

    def test_stop(self):
        self.assertEqual(self.say("stop watching this page"), P.NONE)
        self.say()
        self.front["url"] = "college.example/other"
        self.assertIn("not watching this page", self.say("stop watching this page"))
        self.front["url"] = "www.college.example/notices/"
        self.assertEqual(self.say("stop watching this page"), "OK, I stopped watching this page.")
        self.front["url"] = "college.example/notices"
        self.say()
        self.assertEqual(self.say("stop watching all pages"), "OK, I stopped watching that page.")
        self.assertEqual(json.loads(Path(P.FILE).read_text(encoding="utf-8"))["pages"], [])

    def test_eight_pages_at_most(self):
        for i in range(P.MAX_PAGES):
            self.front["url"] = f"college.example/{i}"
            self.web[f"https://college.example/{i}"] = Resp(body=page(f"Page number {i}."))
            self.say()
        self.front["url"] = "college.example/notices"
        self.assertEqual(self.say(), P.FULL)
        self.front["url"] = "college.example/3"                 # one it has: taken anew, no ninth
        self.assertIn("Watching", self.say())
        self.assertEqual(len(P._pages), P.MAX_PAGES)

    def test_it_gives_up_after_failures_with_growing_gaps(self):
        self.say()
        del self.web[URL]
        start, out = self.now, ""
        for _ in range(P.MAX_FAILS):
            self.assertEqual(out, "")
            self.now = P._pages[0]["next"]
            P.tick()
            out = "".join(getattr(x, "box", x) for x in self.shown)
        self.assertIn("I stopped watching Notices (college.example). I couldn't reach this page", out)
        self.assertGreater(self.now - start, 5 * 3600)
        self.assertEqual(P._pages, [])

    def test_a_sign_in_page_later_is_not_a_change(self):
        self.say()
        self.assertEqual(self.later(html=page(extra='<input type="password">')), "")
        self.assertEqual(P._pages[0]["fails"], 1)

    def test_fourteen_days(self):
        self.say()
        self.now += 14 * 86400
        self.assertIn("14 days are over", self.later())
        self.assertEqual(P._pages, [])

    def test_the_note_waits_out_a_game(self):
        self.say()
        self.game = True
        self.assertEqual(self.later("A brand new notice is here."), "")
        self.game = False
        self.assertIn("A brand new notice", self.later())

    def test_shutting_down_in_the_middle_of_a_check_keeps_the_list(self):
        self.say()
        self.web[URL] = Resp(body=page("Something else now."))
        real = self.get
        with mock.patch.object(P, "_get", lambda url, **kw: (P.stop(), real(url, **kw))[1]):
            self.later()
        self.assertEqual(len(json.loads(Path(P.FILE).read_text(encoding="utf-8"))["pages"]), 1)

    def test_a_long_page_is_not_news_again_and_again(self):
        self.web[URL] = Resp(body=page(*(f"Row number {i} of the table." for i in range(P.SEEN_MOST + 50))))
        self.say()
        self.assertEqual(self.later(), "")

    def test_news_while_he_is_away_stays_until_he_is_back(self):
        self.say()
        self.idle = 3600.0
        self.assertIn("News A", self.later("News A is here."))
        self.assertEqual(self.owners, [P.OURS])
        self.assertEqual(self.later(), "")                          # still up: not shown again
        out = self.later("News A is here.", "News B is here.")
        self.assertIn("News A", out)
        self.assertIn("News B", out)
        P.stop()                                                    # a restart: the box is gone
        self.held = None
        P.enable({}, hooks=self.hooks)
        out = self.later()
        self.assertIn("News A", out)
        self.assertIn("News B", out)
        self.held, self.idle, self.now = None, 0.0, self.now + 60   # his key closed it
        self.assertEqual(self.later(), "")
        self.assertEqual(P._notes, [])

    def test_a_timers_held_box_is_left_alone(self):
        self.say()
        for self.idle in (3600.0, 0.0):
            self.held = True
            self.assertEqual(self.later(f"News at {self.idle} seconds."), "")
        self.held = None
        out = self.later()
        self.assertIn("News at 0.0", out)
        self.assertEqual(P._notes, [])                              # he is here: told once

    def test_no_thread_without_a_watch(self):
        with mock.patch.object(P, "_start", REAL_START), mock.patch.object(P.threading, "Thread") as thread:
            P.start(self.hooks)
            thread.assert_not_called()
            self.say()
            thread.assert_called_once()


class TrickleServer(BaseHTTPRequestHandler):
    """On 127.0.0.1: "/slow" sends a byte at a time for 4 s; "/page" a gzipped page in chunks."""
    protocol_version = "HTTP/1.1"
    closed = threading.Event()

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            return self.end_headers()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/page":
            body = gzip.compress(page("A line from the local server.").encode())
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in (body[:20], body[20:]):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            return self.wfile.write(b"0\r\n\r\n")
        self.send_header("Content-Length", "100000")
        self.end_headers()
        try:
            for _ in range(80):
                self.wfile.write(b"a")
                time.sleep(0.05)
        except OSError:
            self.closed.set()                  # Jarvis hung up
        self.close_connection = True


class RealRequests(unittest.TestCase):
    """The real request against a server on this PC; only the address check is left out."""

    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), TrickleServer)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        for p in (mock.patch.object(P, "_public", lambda host, port: ["127.0.0.1"]),
                  mock.patch.object(P, "TOTAL_S", 0.5)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(P._robots.clear)

    def test_a_trickling_page_meets_the_time_limit_and_is_hung_up_on(self):
        start = time.monotonic()
        with self.assertRaises(P.Cant) as got:
            P.fetch(self.base + "/slow")
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertEqual(str(got.exception), P.UNREACHED)
        self.assertTrue(TrickleServer.closed.wait(2.0))

    def test_a_gzipped_page_in_chunks_is_read(self):
        self.assertIn("A line from the local server.", P.fetch(self.base + "/page")[2])


class Site(BaseHTTPRequestHandler):
    """On 127.0.0.1, standing in for a public site. "/moved?<url>" redirects there."""
    seen: list = []                             # (path, Host header)

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.seen.append((self.path, self.headers["Host"]))
        path, _, to = self.path.partition("?")
        status = {"/robots.txt": 404, "/moved": 302}.get(path, 200)
        body = page("A line from the local server.").encode() if status == 200 else b""
        self.send_response(status)
        if status == 302:
            self.send_header("Location", to.replace("%5B", "[").replace("%5D", "]"))
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Pinned(unittest.TestCase):
    """The address that was checked is the one connected to. Real sockets: a connection to PUBLIC
    lands on the server here, one to anywhere else is only noted."""

    def setUp(self):
        self.lookups, self.dialled, self.answers = [], [], {}
        real = socket.create_connection
        self.server = self.serve()

        def resolve(host, port, *a, **kw):
            self.lookups.append(host)
            got = self.answers.get(host, [host.strip("[]") if host[0].isdigit() or ":" in host else PUBLIC])
            return [(2, 1, 6, "", (got.pop(0) if len(got) > 1 else got[0], port))]

        def connect(address, *a, **kw):
            host, port = address
            if not host[0].isdigit():                       # by name: looks it up, as any client would
                host = resolve(host, port)[0][4][0]
            self.dialled.append(host)
            if host not in (PUBLIC, "127.0.0.1"):
                raise OSError("no route")
            return real(("127.0.0.1", port), *a, **kw)

        Site.seen = []
        for p in (mock.patch.object(P, "_resolve", resolve),
                  mock.patch.object(socket, "create_connection", connect)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(P._robots.clear)

    def serve(self, context=None):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        if context:
            server.socket = context.wrap_socket(server.socket, server_side=True)
            server.handle_error = lambda *a: None
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def url(self, host, path="/page", server=None, scheme="http"):
        return f"{scheme}://{host}:{(server or self.server).server_address[1]}{path}"

    def test_a_name_that_turns_private_after_the_check_is_not_followed_there(self):
        self.answers["rebind.example"] = [PUBLIC, "127.0.0.1"]     # public once, then this PC
        P._robots[self.url("rebind.example", "")] = (P.clock(), [])
        self.assertIn("A line from the local server.", P.fetch(self.url("rebind.example"))[2])
        self.assertEqual(self.lookups, ["rebind.example"])         # the check's: none to connect
        self.assertEqual(self.dialled, [PUBLIC])
        Site.seen.clear()
        with self.assertRaises(P.Cant) as got:                     # asked again: it says this PC now
            P.fetch(self.url("rebind.example"))
        self.assertEqual(str(got.exception), P.LOCAL)
        self.assertEqual(Site.seen, [])

    def test_one_private_address_among_public_ones_refuses(self):
        for bad in ("10.0.0.5", "169.254.169.254", "224.0.0.1", "240.0.0.1", "0.0.0.0", "::1", "fe80::1",
                    "::ffff:127.0.0.1", "64:ff9b::7f00:1"):
            with mock.patch.object(P, "_resolve", lambda h, p, *a: [(2, 1, 6, "", (x, p)) for x in (PUBLIC, bad)]):
                with self.assertRaises(P.Cant, msg=bad):
                    P.fetch(self.url("mixed.example"))
        self.assertEqual(self.dialled, [])

    def test_a_redirect_to_a_private_address_is_refused(self):
        self.answers["inside.example"] = ["192.168.1.1"]
        for to in (self.url("inside.example"), "http://127.0.0.1/", "http://[::ffff:a00:5]/"):
            self.dialled.clear()
            with self.assertRaises(P.Cant, msg=to) as got:
                P.fetch(self.url("site.example", "/moved?" + to))
            self.assertEqual(str(got.exception), P.LOCAL, to)
            self.assertEqual(set(self.dialled), {PUBLIC}, to)

    def test_the_next_checked_address_is_tried(self):
        with mock.patch.object(P, "_resolve", lambda h, p, *a: [(2, 1, 6, "", (x, p)) for x in ("8.8.8.8", PUBLIC)]):
            self.assertIn("A line from the local server.", P.fetch(self.url("site.example"))[2])
        self.assertEqual(self.dialled, ["8.8.8.8", PUBLIC] * 2)

    def test_a_redirect_to_another_public_page_keeps_each_name_in_host(self):
        final, _, lines = P.fetch(self.url("site.example", "/moved?" + self.url("other.example", "/a b")))
        self.assertIn("A line from the local server.", lines)
        self.assertEqual(final, self.url("other.example", "/a%20b"))
        port = self.server.server_address[1]
        self.assertEqual(Site.seen[-1], ("/a%20b", f"other.example:{port}"))

    def test_https_is_verified_against_the_name(self):
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec
        except ImportError:
            self.skipTest("needs cryptography to make a certificate")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pem, key_file = Path(tmp.name) / "cert.pem", Path(tmp.name) / "key.pem"
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "secure.example")])
        now = datetime.now(timezone.utc)
        builder = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(1).not_valid_before(now - timedelta(days=1))
                   .not_valid_after(now + timedelta(days=1)))
        for ext, critical in ((x509.BasicConstraints(ca=True, path_length=None), True),
                              (x509.SubjectAlternativeName([x509.DNSName("secure.example")]), False),
                              (x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False),
                              (x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False),
                              (x509.KeyUsage(True, False, False, False, False, True, False, False, False), True)):
            builder = builder.add_extension(ext, critical)
        pem.write_bytes(builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(pem, key_file)
        names = []
        context.sni_callback = lambda sock, sni, ctx: names.append(sni)
        server = self.serve(context)
        with mock.patch.object(certifi, "where", lambda: str(pem)), \
                mock.patch("requests.certs.where", lambda: str(pem)):
            _, title, lines = P.fetch(self.url("secure.example", server=server, scheme="https"))
            self.assertEqual(title, "Notices")
            self.assertEqual(set(names), {"secure.example"})
            self.assertEqual(Site.seen[-1], ("/page", f"secure.example:{server.server_address[1]}"))
            with self.assertRaises(P.Cant):             # the same certificate, another name
                P.fetch(self.url("wrong.example", server=server, scheme="https"))
        P._robots.clear()
        with self.assertRaises(P.Cant):                 # a certificate nobody trusts
            P.fetch(self.url("secure.example", server=server, scheme="https"))


REAL_START = P._start

if __name__ == "__main__":
    unittest.main()
