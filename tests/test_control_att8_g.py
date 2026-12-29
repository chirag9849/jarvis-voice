"""Attack 8, letter G: secrets, private pages and words that aren't his. Fakes only.

Each hole has its opposite beside it: the ordinary sheet, page, summary or message goes as before."""
import json
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from jarvis import apphooks, control_excel, extras, routines, summarize, titlemask, wincontrol   # noqa: E402
from jarvis.tools import Confirm, Plan  # noqa: E402
from tests import test_control_att8_f as tf, test_control_see as ts, test_wincontrol as tw   # noqa: E402

Raw, P = ts.Raw, ts.P
SECRETS = ("Rosewood@99", "monsoon", "4821", "7712")
WIFI = (P("Network name: Home-5G"), P("Wi-Fi password: Rosewood@99"))
ROUTER = "http://192.168.1.1/wireless.html"


def web(*kids, title="x - Brave", url="https://a.example/x"):
    return ts.FakeScreen(ts.page(*kids, url=url), title=title)


class ExcelColumns(unittest.TestCase):
    def hidden(self, text, *kept):
        for x in SECRETS:
            self.assertNotIn(x, text)
        for x in kept:
            self.assertIn(x, text)

    def test_what_excel_says(self):
        cols = {"A": ["Site", None, "HDFC"], "C": ["Password", None, "x"], "D": [None, "PIN", 4821.0]}

        def rng(area):
            v = cols[area[0]]
            return NS(Value2=tuple((x,) for x in v))
        x = NS(Windows=[NS(Hwnd=5, ActiveSheet=None), NS(Hwnd=7, ActiveSheet=NS(Range=rng))])
        self.assertEqual(control_excel.headings(7, ["A", "C", "D"], 300, x), {"C": "pass", "D": "code"})
        self.assertIsNone(control_excel.headings(8, ["A"], 300, x))       # another Excel


class NoPictureOfASecret(unittest.TestCase):

    def test_the_screen_agent(self):
        why = ts.see(web(*WIFI, url=ROUTER)).picture_no()
        self.assertIn("no picture", why)
        self.assertNotIn("Rosewood", why)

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


class HeadKind(unittest.TestCase):
    def test_headings(self):
        for t, want in (("Password", "pass"), ("PIN", "code"), ("CVV", "code"), ("Account no", "account"),
                        ("Cost", ""), ("Code name", ""), ("Account manager", ""), ("Opinion", "")):
            self.assertEqual(titlemask.head_kind(t), want, t)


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


    def test_without_control_mode_as_before(self):
        did = []
        c = Confirm("Close it?", lambda: did.append(1) or "Closed.", kind="close")
        self.assertEqual((apphooks.AppHooks(NS(control=None)).closing(c), did), ("Closed.", [1]))


# ---- the paid run of 22 Dec: a program that went at once, and needless questions ------------------------


if __name__ == "__main__":
    unittest.main()
