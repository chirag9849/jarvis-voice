"""jarvis/control_world.py on a made-up PC (tests/fake_world.py), and the pure parts of
control_pc.py. No real window, file outside a temporary folder, or key press."""
import copy
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import control_brain, control_hands, control_see, control_world as cw
from jarvis.control_parts import Said
from tests import fake_world


def said(text, *before, **kw):
    return Said(text, texts=tuple(before), **kw)


def brave(n, showing=1, site=None):
    return {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Tab", "front": True}],
            "tabs": [{"id": f"t{i}", "win": "w1", "pos": i, "site": site or f"site{i}.com",
                      "title": f"Page number {i} with quite a long title about something",
                      "showing": i == showing} for i in range(1, n + 1)]}


YT = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gmail", "front": True},
                  {"id": "w2", "exe": "winword.exe", "title": "Budget 2027.docx - Word", "saved": False},
                  {"id": "w3", "exe": "notepad.exe", "title": "todo - Notepad"}],
      "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "youtube", "title": "Cricket"},
               {"id": "t2", "win": "w1", "pos": 2, "site": "gmail", "title": "Inbox", "showing": True},
               {"id": "t3", "win": "w1", "pos": 3, "site": "youtube", "title": "Lo-fi"},
               {"id": "t4", "win": "w1", "pos": 4, "site": "youtube", "title": "News"}]}


class Base(unittest.TestCase):
    def make(self, world):
        self.world, _, _, self.pc = fake_world.make(copy.deepcopy(world))
        self.world.snapshot()

    def do(self, name, args, words="", *before, cancel=None):
        return self.world.run(name, args, said(words, *before), cancel)

    def ids(self):
        s = self.world.snapshot()
        return {x.id for x in [*s.windows, *s.tabs]}


class WhatClaudeReads(Base):
    def test_tabs_in_their_real_order_with_their_count(self):
        self.make(YT)
        text = self.world.snapshot().text()
        for part in ("YouTube 1 of 3", "YouTube 2 of 3", "YouTube 3 of 3"):
            self.assertIn(part, text)
        self.assertLess(text.index("t1"), text.index("t3"))
        s = self.world.snapshot()
        self.assertEqual((s.front, s.showing), ("w1", "t2"))

    def test_36_tabs_fit_and_it_says_what_is_left_out(self):
        self.make(brave(36, showing=30))
        s = self.world.snapshot()
        for room in (2500, 1200):
            text = s.text(room)
            self.assertLessEqual(len(text), room)
            self.assertIn("t30", text)           # the one he looks at is never left out
            shown = [i for i in range(1, 37) if f"t{i} " in text or f"t{i}:" in text]
            if len(shown) < 36:
                self.assertRegex(text, rf"\b{36 - len(shown)}\b.*(?:more|not listed|left out)")
        whole = self.do("list_open", {}).text
        for i in range(1, 37):
            self.assertRegex(whole, rf"\bt{i}\b")

    def test_two_windows_of_one_app(self):
        self.make({"windows": [{"id": "w1", "exe": "excel.exe", "title": "Sales.xlsx - Excel", "front": True},
                               {"id": "w2", "exe": "excel.exe", "title": "Budget.xlsx - Excel"}]})
        self.assertTrue(self.do("switch", {"id": "w2"}, "switch to the budget").ok)
        self.assertEqual(self.world.snapshot().front, "w2")
        got = self.do("close", {"ids": ["w1"]}, "close the sales one")
        self.assertTrue(got.ok, got.text)
        self.assertEqual(self.ids(), {"w2"})
        self.do("open", {"items": [{"kind": "app", "name": "calculator"}]}, "open calculator")
        got = self.do("close", {"ids": ["w2"]}, "close that one")
        self.assertTrue(got.ask)                 # "that one" is the calculator now: he is asked


CODES = {"windows": [
    {"id": "w1", "exe": "brave.exe", "title": "482913 is your code - Gmail - Brave", "front": True},
    {"id": "w2", "exe": "phoneexperiencehost.exe", "title": "Asha Verma: 7734 for the locker - Phone Link"},
    {"id": "w3", "exe": "notepad.exe", "title": "password: hunter2zebra - Notepad", "saved": False},
    {"id": "w4", "exe": "winword.exe", "title": "Letter 2027.docx - Word"},
    {"id": "w5", "exe": "msedge.exe", "title": "Gifts for Nisha - [InPrivate] - Microsoft Edge"},
    {"id": "w6", "exe": "msedge.exe", "title": "Your OTP is 553107 - Outlook - Microsoft Edge"},
    {"id": "w7", "exe": "shellexperiencehost.exe", "title": "New notification from Bank: 661204"}],
    "tabs": [
    {"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "482913 is your code - Gmail", "showing": True},
    {"id": "t2", "win": "w1", "pos": 2, "site": "whatsapp", "title": "(3) Kabir: 90417 for the gate - WhatsApp"},
    {"id": "t3", "win": "w1", "pos": 3, "site": "youtube", "title": "Best songs of 1998"},
    {"id": "t4", "win": "w1", "pos": 4, "site": "", "title": "Messages for web: 30655 from Asha"}]}
SECRETS = ("482913", "7734", "hunter2zebra", "553107", "661204", "90417", "30655", "Nisha")


class TitlesWithSecrets(Base):
    """A title is words from outside: no code in one reaches Claude, a line or the log."""

    def clean(self, *texts):
        for text in texts:
            for x in SECRETS:
                self.assertNotIn(x, str(text))

    def test_what_claude_reads(self):
        self.make(CODES)
        s = self.world.snapshot()
        whole = self.do("list_open", {}).text
        for text in (s.text(), s.text(700), whole, self.do("list_open", {"word": "gmail"}).text,
                     self.do("list_open", {"word": "482913"}).text.replace("Nothing open has", "")):
            self.clean(text)
        for part in ("Gmail", "Asha Verma", "Kabir", "Best songs of 1998", "Letter 2027.docx",
                     "a private window of"):
            self.assertIn(part, whole)

    def test_lines_and_lists_after_steps(self):
        self.make(CODES)
        for name, args in (("switch", {"id": "t2"}), ("switch", {"id": "w3"}), ("switch", {"id": "w2"}),
                           ("switch", {"id": "w5"}), ("mark", {"id": "t1"}), ("mark", {"id": "w5"}),
                           ("close", {"ids": ["t1"]}), ("close", {"ids": ["w5"]}), ("reopen", {}),
                           ("switch", {"id": "t1"})):
            d = self.do(name, args, "close the gmail tab and the private window")
            self.clean(d.text, d.ask, d.step and d.step.line, self.world.snapshot().text())

    def test_the_question_names_the_window_and_no_code(self):
        self.make(CODES)
        d = self.do("close", {"ids": ["w2", "w3", "w5", "w6", "t1"]}, "close those")
        self.clean(d.ask, d.text, d.step.line)
        for part in ("Asha Verma", "Notepad", "a private window of Edge", "Gmail tab"):
            self.assertIn(part, d.ask)
        self.assertIn("482913 is your code - Gmail", str(d.step.targets))     # for his words, here

    def test_unsaved_work_is_asked_without_the_password(self):
        self.make(CODES)
        d = self.do("close", {"ids": ["w3"]}, "close notepad")
        self.assertIn("unsaved", d.ask)
        self.clean(d.ask, d.text)

    def test_his_words_find_it_by_the_real_title(self):
        self.make(CODES)
        for words, id_ in (("close the Gmail one", "t1"), ("close the Kabir tab", "t2"),
                           ("close the letter", "w4")):
            d = self.do("close", {"ids": [id_]}, words)
            self.assertEqual((d.ok, d.ask), (True, ""), words)
        x = cw.Tab(1, "482913 is your code - Gmail", "gmail", "Gmail")
        self.assertTrue(cw._fits("482913", x))

    def test_lines_of_the_older_actions(self):
        self.make(CODES)
        for go in (lambda: 'Closed the "482913 is your code" tab.',
                   lambda: (_ for _ in ()).throw(cw.Problem('The "(3) Kabir: 90417 for the gate" tab is gone.')),
                   lambda: (_ for _ in ()).throw(cw.Choice('Which one: "482913 is", or Gifts for Nisha - [InPrivate]?')),
                   lambda: (_ for _ in ()).throw(cw.NeedOk('Close "Your OTP is 553107"?', lambda: "", cw.Step(
                       "B", 'Close "Your OTP is 553107"?', targets=("Your OTP is 553107",))))):
            d = self.world._guard(go)
            self.clean(d.text, d.ask, d.step and d.step.line)
        self.assertEqual(d.step.targets, ("Your OTP is 553107",))
        self.clean(self.world.outside(lambda: 'Closed the "482913 is your code" tab.').text)

    def test_the_log(self):
        self.make(CODES)
        title = CODES["tabs"][0]["title"]
        def broken(*a):
            raise RuntimeError(title)
        self.pc.show_tab = broken
        with self.assertLogs("jarvis.control_world", "DEBUG") as got:
            d = self.do("switch", {"id": "t2"})
            self.world.outside(broken)
            self.world._guard(broken)
        self.assertFalse(d.ok)
        self.assertIn("RuntimeError", "\n".join(got.output))
        self.clean("\n".join(got.output), d.text)

    def test_a_store_app_is_called_by_its_title(self):
        w = cw.Win(1, 1, "applicationframehost.exe", "WhatsApp: 90417 is the gate", "WhatsApp: 90417 is the gate")
        self.clean(cw.label(w), cw.State(windows=[w])._win_line(w, 60))
        self.assertIn("WhatsApp", cw.label(w))

    def test_a_tab_in_a_private_window(self):
        self.make({"windows": [{"id": "w1", "exe": "brave.exe", "title": "Gifts for Nisha - Brave (Private)", "front": True}],
                   "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "", "title": "Gifts for Nisha", "showing": True}]})
        s = self.world.snapshot()
        self.assertIn("a private window of Brave", s.text())
        self.clean(s.text(), self.do("list_open", {}).text, self.do("list_open", {"word": "gifts"}).text,
                   self.do("close", {"ids": ["t1"]}, "hmm").text)

    def test_no_title_rather_than_a_raw_one(self):
        cw._seen.cache_clear()
        with mock.patch.object(control_see, "Hide", side_effect=RuntimeError("482913")), \
                self.assertLogs("jarvis.control_world", "INFO") as got:
            line = cw.label(cw.Tab(1, "482913 is your code - Gmail", "gmail", "Gmail"))
        cw._seen.cache_clear()
        self.clean(line, *got.output)

    def test_what_plays_and_files(self):
        s = cw.State(files=[("f1", "password=hunter2zebra.txt")],
                     slow=cw.Slow(playing=["Chrome (482913 is your code)"], paused=["Chrome (Your OTP is 553107)"]))
        self.clean(s.text())


class Ids(Base):
    def test_an_id_is_never_given_again(self):
        self.make(YT)
        self.do("close", {"ids": ["w3"]}, "close notepad")
        got = self.do("open", {"items": [{"kind": "app", "name": "notepad"}]}, "open notepad")
        self.assertNotIn("w3", got.opened)
        self.assertEqual(len(got.opened), 1)

    def test_without_runtime_ids_the_others_keep_theirs(self):
        self.make(YT)
        self.pc.no_rids = True
        before = {t.title: t.id for t in self.world.snapshot().tabs}
        self.pc.he("close", next(t.id for t in self.pc.tabs if t.title == "Inbox"))
        after = {t.title: t.id for t in self.world.snapshot().tabs}
        self.assertEqual({k: v for k, v in before.items() if k != "Inbox"}, after)

    def test_same_titles_without_runtime_ids_are_two_tabs(self):
        w = brave(3, site="youtube")
        for t in w["tabs"]:
            t["title"] = "New Tab"
        self.make(w)
        self.pc.no_rids = True
        self.assertEqual(len({t.id for t in self.world.snapshot().tabs}), 3)

    def test_a_tab_closed_meanwhile(self):
        self.make(YT)
        self.pc.he("close", "t3")
        for name, args in (("switch", {"id": "t3"}), ("close", {"ids": ["t3"]})):
            got = self.do(name, args, "close the lo-fi tab")
            self.assertFalse(got.ok)
            self.assertIn("not open any more", got.text)
            self.assertIn("t4", got.text)        # what is there now
        self.assertEqual(self.ids(), {"w1", "w2", "w3", "t1", "t2", "t4"})

    def test_an_id_that_never_was(self):
        self.make(YT)
        got = self.do("switch", {"id": "t99"}, "open that tab")
        self.assertFalse(got.ok)
        self.assertIn("w2", got.text)


class Closing(Base):
    def test_unsaved_work_stays_and_is_not_called_closed(self):
        self.make(YT)
        got = self.do("close", {"ids": ["w2"]}, "close word")
        self.assertFalse(got.ok)
        self.assertEqual(got.closed, [])
        self.assertIn("still open", got.text)
        self.assertIn("w2", self.ids())

    def test_what_it_opened_closes_without_a_question(self):
        self.make(YT)
        opened = self.do("open", {"items": [{"kind": "app", "name": "calculator"},
                                            {"kind": "app", "name": "paint"}]},
                         "open calculator and paint").opened
        got = self.do("close", {"ids": opened}, "that's enough of those")
        self.assertTrue(got.ok, got.text)
        self.assertFalse(got.ask)

    def test_a_tab_it_opened_that_shows_another_site_now_is_his(self):
        self.make(YT)
        new = self.do("open", {"items": [{"kind": "site", "name": "wikipedia"}]}, "open wikipedia").opened
        tab = next(i for i in new if i.startswith("t"))
        t = self.pc.by_id(tab)
        t.site, t.site_name, t.title = "gmail", "Gmail", "A draft"
        self.assertTrue(self.do("close", {"ids": [tab]}, "enough of those").ask)

    def test_his_own_closes_only_when_he_named_it(self):
        self.make(YT)
        got = self.do("close", {"ids": ["w3"]}, "too much on my screen")
        self.assertTrue(got.ask)
        self.assertIn("w3", self.ids())
        self.assertTrue(got.go().ok)             # allowed: now, and only that
        self.assertEqual(self.ids(), {"w1", "w2", "t1", "t2", "t3", "t4"})

    def test_many_by_what_he_said(self):
        self.make(YT)
        self.do("switch", {"id": "t3"}, "open the second youtube tab")
        got = self.do("close", {"ids": ["t1", "t4"]}, "close all the youtube tabs except this one")
        self.assertTrue(got.ok, got.text)
        self.assertEqual(self.world.snapshot().showing, "t3")
        self.assertIn("t2", self.ids())

    def test_a_whole_browser_asks_once(self):
        self.make(YT)
        for ids in (["w1"], ["t1", "t2", "t3", "t4"]):
            got = self.do("close", {"ids": ids}, "close brave")
            self.assertIn("4 tabs", got.ask)
            self.assertIn("w1", self.ids())
        self.assertTrue(got.go().ok)
        self.assertEqual(self.ids(), {"w2", "w3"})

    def test_a_browser_whose_tabs_cant_be_read_asks_too(self):
        self.make(YT)
        self.pc.tabs_fail = True
        self.assertIn("all its tabs", self.do("close", {"ids": ["w1"]}, "close brave").ask)

    def test_after_his_ok_only_what_is_still_the_same(self):
        self.make(YT)
        got = self.do("close", {"ids": ["t1", "t3"]}, "tidy up")
        self.pc.by_id("t1").title = "My upload, 80 percent"
        self.pc.he("close", "t3")
        done = got.go()
        self.assertFalse(done.ok)
        self.assertIn("t1", self.ids())
        self.assertIn("something else now", done.text)
        self.assertIn("already closed", done.text)

    def test_jarvis_and_second_brain_never(self):
        self.make({"windows": [{"id": "w1", "exe": "pythonw.exe", "title": "Jarvis", "front": True},
                               {"id": "w2", "exe": "pythonw.exe", "title": "Second Brain"}]})
        for i, name in (("w1", "jarvis"), ("w2", "second brain")):
            got = self.do("close", {"ids": [i]}, f"close {name}")
            self.assertFalse(got.ok or got.ask)
        self.assertEqual(self.ids(), {"w1", "w2"})

    def test_unsure_words_never_close_his_things(self):
        self.make(YT)
        got = self.world.run("close", {"ids": ["w3"]}, Said("close notepad", unsure=True), None)
        self.assertTrue(got.ask)

    def test_he_stops_it(self):
        self.make(YT)
        stop = threading.Event()
        stop.set()
        got = self.do("close", {"ids": ["w3"]}, "close notepad", cancel=stop)
        self.assertFalse(got.ok)
        self.assertIn("w3", self.ids())


def many(*more, front="w1", unsaved=()):
    """Four Word windows, three Notepads, two Excels, one Paint."""
    names = [("winword.exe", f"{n}.docx - Word") for n in ("Budget", "Letter", "Report", "Speech")] + \
        [("notepad.exe", f"{n} - Notepad") for n in ("todo", "ideas", "songs")] + \
        [("excel.exe", f"{n}.xlsx - Excel") for n in ("Marks", "Rent")] + [("mspaint.exe", "cat - Paint"), *more]
    return {"windows": [{"id": f"w{i}", "exe": e, "title": t, "front": f"w{i}" == front,
                         "saved": f"w{i}" not in unsaved} for i, (e, t) in enumerate(names, 1)]}


WORD, PADS, EXCEL = ["w1", "w2", "w3", "w4"], ["w5", "w6", "w7"], ["w8", "w9"]


class AllOfOneApp(Base):
    """He names the app and says "all": no question, however many (second safety review, c)."""

    def close(self, words, ids, world=None, **kw):
        self.make(world or many())
        self.before = self.ids()
        return self.world.run("close", {"ids": ids}, said(words, **kw), threading.Event())

    def goes(self, words, ids, world=None, **kw):
        d = self.close(words, ids, world, **kw)
        with self.subTest(words):
            self.assertEqual((d.ask, d.ok), ("", True), d.text)
            self.assertEqual(self.ids(), self.before - set(ids) - {
                t["id"] for t in (world or {}).get("tabs", ()) if t["win"] in ids})
        return d

    def asks(self, words, ids, world=None, **kw):
        d = self.close(words, ids, world, **kw)
        with self.subTest(words):
            self.assertTrue(d.ask, d.text)
            self.assertEqual(d.need, "ok")
            self.assertEqual(self.ids(), self.before)
        return d

    def test_at_once(self):
        for words, ids, front in (
                ("close all Word windows", WORD, "w1"), ("close every Word document", WORD, "w10"),
                ("saare Word band karo", WORD, "w5"), ("sab notepad band kar do", PADS, "w1"),
                ("Jarvis, please close all the Notepads now", PADS, "w5"),
                ("close the Word windows", WORD, "w1"), ("close the notepads", PADS, "w1"),
                ("close all Word and Excel windows", WORD + EXCEL, "w1"),
                ("close the other Notepads", ["w5", "w7"], "w6"),
                ("close all the other word windows", ["w1", "w2", "w4"], "w3"),
                ("close all Word windows except the report", ["w1", "w2", "w4"], "w1"),
                ("close all Word windows but this one", ["w1", "w2", "w3"], "w4"),
                ("close all word windows, not the letter", ["w1", "w3", "w4"], "w1"),
                ("close Paint and all the Notepads", ["w10", *PADS], "w1")):
            self.goes(words, ids, many(front=front))

    def test_the_second_hearing_may_name_it(self):
        self.goes("close all bird windows", WORD, alt="close all Word windows")

    def test_what_he_did_not_say_still_asks(self):
        for words, ids, front in (
                ("close all the windows", WORD, "w1"), ("tidy up", WORD, "w1"),
                ("close all Word windows", WORD + ["w8"], "w1"),       # Excel among them
                ("close all Word windows", ["w1", "w2", "w3"], "w1"),  # one is left out, unsaid
                ("close Word", WORD, "w1"),                            # one of them, or all?
                ("close all Word windows about tax", WORD, "w1"),
                ("close all Word windows if they are saved", WORD, "w1"),
                ("don't close all the Word windows", WORD, "w1"),
                ("close all Word windows later", WORD, "w1"),
                ("close three Word windows", ["w1", "w2", "w3"], "w1"),
                ("close the other Notepads", PADS, "w6"),              # the one in front too
                ("open all the Word windows", WORD, "w1"), ("save all the Word windows", WORD, "w1"),
                ("close all Word windows except the report", WORD, "w1"),
                ("close all Word windows, not the report", WORD, "w1")):
            self.asks(words, ids, many(front=front))
        self.asks("close all Word windows", WORD, unsure=True)

    def test_two_with_the_one_in_front_are_not_the_other_ones(self):
        w = many()
        w["windows"] = [x for x in w["windows"] if x["id"] in ("w5", "w6")]
        w["windows"][0]["front"] = True
        self.asks("close the other notepads", ["w5", "w6"], w)

    def test_undo_brings_them_back(self):
        got = self.goes("close all the Notepads", PADS)
        self.assertTrue(got.undo().ok)
        self.assertEqual(len(self.ids()), len(self.before))

    def test_every_window_of_the_browser_by_its_name(self):
        for words in ("close every Brave window", "close all browser windows", "saare Brave band karo"):
            self.goes(words, ["w1", "w2"], TWO)
        self.goes("close the other Brave window", ["w2"], TWO)
        for words, ids in (("close brave", ["w1"]), ("close all the windows", ["w1", "w2"]),
                           ("close the thesis", ["w1"]), ("close every Chrome window", ["w1", "w2"]),
                           ("close all the YouTube tabs in Brave", ["w1", "w2"]),
                           ("close all Brave tabs", ["w1", "w2"]), ("close the brave windows", ["w1", "w2"]),
                           ("close every Brave window with a song", ["w1", "w2"])):
            self.assertIn("Brave", self.asks(words, ids, TWO).ask)

    def test_another_browser_is_not_closed_for_one_pages_title(self):
        w = {"windows": [{"id": "w1", "exe": "chrome.exe", "app": "Google Chrome", "front": True,
                          "title": "Pasta recipes - Google Chrome"},
                         {"id": "w2", "exe": "chrome.exe", "app": "Google Chrome",
                          "title": "Maps - Google Chrome"},
                         {"id": "w3", "exe": "notepad.exe", "title": "todo - Notepad"}]}
        self.goes("close every Chrome window", ["w1", "w2"], w)
        self.goes("close the other Chrome window", ["w2"], w)
        self.goes("close this window", ["w1"], w)
        for words in ("close the pasta recipes", "close the pasta page", "close this tab"):
            d = self.asks(words, ["w1"], w)
            self.assertIn("Google Chrome with all its tabs", d.ask)
            self.assertNotIn("Pasta", str(d.step.targets))

    def test_a_tab_is_never_all_of_brave(self):
        """His own order of 23 Dec 2026, heard as "Close this app." and "Close this tab."."""
        for words, alt in (("Close this app.", "Close this tab."), ("Close this tab.", "Close this app."),
                           ("Close this tab.", ""), ("I just want you to close this one brave tab.", ""),
                           ("ye tab band karo", "")):
            with self.subTest(words, alt=alt):
                d = self.close(words, ["w1"], brave(4, showing=2), alt=alt)
                self.assertFalse(d.ask, d.text)
                self.assertEqual(self.ids(), self.before - {"t2"})
        for words in ("Close this app.", "close Brave", "close the Brave window", "close this window with the tab"):
            self.assertIn("with all 4 tabs", self.asks(words, ["w1"], brave(4)).ask)

    def test_a_tab_that_does_not_show_or_was_not_read_closes_nothing(self):
        w = brave(4)
        w["tabs"][2].update(site="mail.google.com", title="Inbox - Gmail")
        d = self.close("close the Gmail tab", ["w1"], w)
        self.assertIn("give the id of the tab", d.text)
        self.assertEqual((self.ids(), d.ask), (self.before, ""))
        self.make(brave(4))
        read = self.pc.read
        self.pc.read = lambda: cw.Raw(read().windows, [], False)
        d = self.world.run("close", {"ids": ["w1"]}, said("close this tab"), threading.Event())
        self.assertIn("could not be read", d.text)
        self.assertFalse(d.ask)

    def test_only_unsaved_work_is_asked_about_and_in_one_question(self):
        d = self.close("close all Word windows", WORD, many(unsaved=("w2", "w4")))
        self.assertEqual(self.ids(), self.before - {"w1", "w3"})
        self.assertEqual((d.ok, d.need, sorted(d.closed)), (False, "choice", ["w1", "w3"]))
        self.assertIsNone(d.go)                  # no "allowed" throws his work away here
        self.assertEqual(d.ask, 'Closed 2. Word "Letter.docx" and Word "Speech.docx" are still open with '
                                "unsaved work. Save them, or close them without saving?")
        self.assertEqual(self.world._last, ["w2", "w4"])       # "them" in his answer
        self.assertTrue(d.undo().ok)             # what did close can come back

    def test_one_that_only_waits_behind_it_is_not_called_unsaved(self):
        self.make(many(unsaved=("w1", "w2")))
        real, self.pc.asking = self.pc.asking, lambda w: w.id == "w1" and real(w)
        d = self.do("close", {"ids": WORD}, "close all Word windows")
        self.assertIn('Word "Budget.docx" is still open with unsaved work. Save it,', d.ask)
        self.assertIn('Word "Letter.docx" can only close after that', d.ask)

    def test_a_star_in_the_title_says_it_too(self):
        self.make({"windows": [{"id": "w1", "exe": "notepad.exe", "title": "*todo - Notepad", "saved": False}]})
        self.pc.asking = lambda w: False
        self.assertIn("unsaved work", self.do("close", {"ids": ["w1"]}, "close notepad").ask)

    def test_what_he_wants_to_keep_is_never_closed_unasked(self):
        """Claude calls close for a thing that stands in the "don't", "keep", "mat" or "not" part."""
        pc = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Mail - Brave", "front": True},
                          {"id": "w2", "exe": "winword.exe", "title": "Lease.docx - Word"},
                          {"id": "w3", "exe": "excel.exe", "title": "Wages.xlsx - Excel"},
                          {"id": "w4", "exe": "excel.exe", "title": "Stock.xlsx - Excel"},
                          {"id": "w5", "exe": "notepad.exe", "title": "todo - Notepad"}],
              "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "gmail", "title": "Inbox"},
                       {"id": "t2", "win": "w1", "pos": 2, "site": "youtube",
                        "title": "Do not disturb live - YouTube", "showing": True},
                       {"id": "t3", "win": "w1", "pos": 3, "site": "keep.google.com", "title": "Google Keep"}]}
        for words, id_ in (
                ("don't close Word", "w2"), ("please do not shut Word", "w2"), ("keep Word open", "w2"),
                ("Word band mat karna", "w2"), ("Word mat band karo", "w2"), ("Word khula rakho", "w2"),
                ("\u0935\u0930\u094d\u0921 \u092c\u0902\u0926 \u092e\u0924 \u0915\u0930\u0928\u093e", "w2"),
                ("close all Excel windows, not the wages", "w3"), ("saare Excel band karo, wages nahi", "w3"),
                ("wages ke alawa saare Excel band karo", "w3"), ("don't close Word and Excel", "w4"),
                ("close Notepad but keep Word open", "w2"), ("save Word but don't close it", "w2"),
                ("don't close this", "t2"), ("don't close anything", "w5"), ("I don't want to close Word", "w2"),
                ("close Word, no wait, don't close it", "w2")):
            with self.subTest(words):
                self.make(pc)
                self.world.snapshot()
                d = self.do("close", {"ids": [id_]}, words)
                self.assertTrue(d.ask, d.text)
                self.assertEqual(d.step.targets, ())     # no "allowed" of the order counts for it
                self.assertIsNotNone(self.world.snapshot().get(id_))
        for words, id_ in (
                ("why don't you close Word", "w2"), ("don't forget to close Word", "w2"),
                ("close Word, don't save it", "w2"), ("don't close Excel, close Word", "w2"),
                ("don't close everything, only Word", "w2"), ("close Google Keep", "t3"),
                ("close the do not disturb tab", "t2"), ("Word nahi chahiye, band karo", "w2"),
                ("Word is not responding, close it", "w2"), ("don't keep Word open, close it", "w2"),
                ("close Word and keep Excel", "w2"), ("wages ke alawa saare Excel band karo", "w4")):
            with self.subTest(words):
                self.make(pc)
                self.world.snapshot()
                self.assertFalse(self.do("close", {"ids": [id_]}, words).ask)
                self.assertIsNone(self.world.snapshot().get(id_))

    def test_a_dont_counts_for_what_jarvis_opened_too(self):
        self.make(YT)
        self.world.snapshot()
        self.do("open", {"items": [{"kind": "app", "name": "paint"}]}, "open paint")
        new = self.world.snapshot().front
        self.assertTrue(self.do("close", {"ids": [new]}, "don't close Paint").ask)
        self.assertTrue(self.do("close", {"ids": [new]}, "close Paint").ok)

    def test_not_asked_what_he_said_already_nor_twice(self):
        for words in ("close all Word windows without saving", "save and close all Word windows"):
            d = self.close(words, WORD, many(unsaved=("w2",)))
            self.assertEqual(d.ask, "")
            self.assertIn("still open", d.text)
            self.assertIn("answer that dialog now: switch to w2", d.text)
        self.make(many(unsaved=("w2",)))
        d = self.do("close", {"ids": ["w2"]}, "close the letter")
        self.assertIn("he decides there", d.text)
        self.make(many(unsaved=("w2",)))
        self.assertTrue(self.do("close", {"ids": ["w2"]}, "close the letter").ask)
        self.assertFalse(self.do("close", {"ids": ["w2"]}, "close the letter").ask)    # its dialog is up


class OldQuestions(unittest.TestCase):
    """"Allowed, allowed" questions of the older actions, as control_pc gets them."""

    def setUp(self):
        from jarvis import control_pc
        self.m, self.did = control_pc, []
        self.pc = control_pc.PC.__new__(control_pc.PC)
        self.world = cw.World(pc=fake_world.make(copy.deepcopy(YT))[3])

    def run_(self, *outs):
        """An older action whose questions follow each other; the last out is what it says."""
        from jarvis.tools import Confirm, Plan
        outs = list(outs)

        def nxt():
            o = outs.pop(0)
            if isinstance(o, tuple):
                return Confirm(o[0], lambda: (self.did.append(o[0]), nxt())[1], o[1])
            return o
        self.world.pc.play = lambda *a: self.pc._go(lambda: Plan("x", nxt))
        with mock.patch.object(self.m, "_ready", lambda: None):
            return self.world.run("play", {"query": "x", "on": "youtube"}, said("play x"), threading.Event())

    def allow(self, d):
        with mock.patch.object(self.m, "_ready", lambda: None):
            return d.go(threading.Event())

    def test_what_is_easy_to_take_back_is_done_at_once(self):
        for kind in ("like", "settings", "signin", "type", "task"):
            self.did.clear()
            d = self.run_((f"Do {kind}?", kind), None)
            self.assertEqual((d.ask, self.did), ("", [f"Do {kind}?"]))

    def test_the_rest_waits_and_says_what_it_is(self):
        for kind in ("send", "chat", "close_all", "mixed", "account_change", "settings_other", "", "new kind"):
            self.did.clear()
            d = self.run_(('Send "see you" to Rohan on WhatsApp?', kind), "Sent.")
            self.assertEqual((d.need, self.did), ("ok", []))
            self.assertEqual((d.step.kind, d.step.targets, d.step.text, d.step.place),
                             ("B", ("Rohan",), "see you", ("WhatsApp",)))
            self.assertFalse(control_brain.allow.changed(d))
            self.assertEqual(self.allow(d).text, "Sent.")
        self.assertTrue(self.run_(("Pay 500 to Ramesh?", "mixed"), None).step.money)
        self.assertEqual(self.run_(("Do it?", ""), None).step.targets, ())

    def test_allowed_for_one_page_only(self):
        d = self.run_(("Do it?", ""), None)
        self.world.run("switch", {"id": "w3"}, said("x"), None)
        self.assertTrue(control_brain.allow.changed(d))

    def test_a_second_question_after_his_allowed_is_asked(self):
        d = self.allow(self.run_(("Send it?", "send"), ("Send it again?", "send"), "Sent."))
        self.assertEqual((d.ok, d.ask, d.need, self.did), (False, "Send it again?", "ok", ["Send it?"]))
        self.assertEqual(self.allow(d).text, "Sent.")

    def test_a_failure_after_his_allowed_is_no_success(self):
        from jarvis.tools import Failed, Question
        self.assertFalse(self.allow(self.run_(("Send it?", "send"), Failed("It didn't go."))).ok)
        d = self.allow(self.run_(("Send it?", "send"), Question("Which Rohan?")))
        self.assertEqual((d.ok, d.need, d.ask), (False, "choice", "Which Rohan?"))


class Terminate(Base):
    """"terminate" ends it before the next single thing, and it says what was done and what not."""

    WORK = {"windows": [{"id": f"w{i}", "exe": f"app{i}.exe", "title": f"Work {i}", "front": i == 1}
                        for i in range(1, 6)]}

    def on(self, method, n=1):
        """He says it while the n-th call of this PC method runs."""
        stop, real, calls = threading.Event(), getattr(self.pc, method), []

        def fn(*a, **kw):
            calls.append(a)
            if len(calls) == n:
                stop.set()
            return real(*a, **kw)
        setattr(self.pc, method, fn)
        return stop, calls

    def test_windows_after_his_ok(self):
        for n in (1, 3):
            self.make(self.WORK)
            asked = self.do("close", {"ids": [f"w{i}" for i in range(1, 6)]}, "tidy up")
            stop, calls = self.on("close_window", n)
            got = control_brain.Conversation(None, [self.world])._go(asked, stop)
            self.assertEqual((len(calls), len(self.ids()), len(got.closed)), (n, 5 - n, n))
            self.assertFalse(got.ok)
            self.assertIn(f"Stopped: {n} of 5 closed. Left as they were: ", got.text)
            self.assertNotIn("Work 1 (w1),", got.text.split("Left as")[1])
            self.assertIn("(w5)", got.text.split("Left as")[1])
            self.assertTrue(got.undo().ok)       # and what did close comes back
            self.assertEqual(len(self.ids()), 5)

    def test_before_the_first_one(self):
        self.make(self.WORK)
        asked = self.do("close", {"ids": ["w2", "w3"]}, "tidy up")
        stop = threading.Event()
        stop.set()
        self.assertFalse(asked.go(stop).ok)
        self.assertEqual(len(self.ids()), 5)

    def test_tabs(self):
        self.make(YT)
        stop, calls = self.on("close_tab")
        got = self.do("close", {"ids": ["t1", "t3", "t4"]}, "close all the youtube tabs", cancel=stop)
        self.assertEqual((len(calls), got.closed), (1, ["t1"]))
        self.assertIn("1 of 3 closed", got.text)
        self.assertEqual([e for e in self.pc.log if e[0] in ("show", "front")], [])

    def test_opening_several_and_the_wait_for_them(self):
        items = {"items": [{"kind": "app", "name": n} for n in ("calculator", "paint", "word")]}
        self.make(YT)
        stop, calls = self.on("launch")
        got = self.do("open", items, "open calculator, paint and word", cancel=stop)
        self.assertEqual((len(calls), len(got.opened)), (1, 1))
        self.assertIn("Stopped. Not opened: paint, word.", got.text)
        self.assertFalse(got.ok)
        self.assertTrue(got.undo().ok)
        # nothing came yet: he stops it while Jarvis waits for the window
        self.make(YT)
        self.pc.deaf.add("calculator")
        stop, sleeps = self.on("sleep", 3)
        t = self.pc.t
        got = self.do("open", {"items": items["items"][:1]}, "open calculator", cancel=stop)
        self.assertLess(self.pc.t - t, 1.5)      # not the whole OPEN_WAIT_S
        self.assertTrue(got.unsure and not got.ok, got.text)
        self.assertIn("not", got.text)
        self.assertTrue(got.text.endswith("Stopped."), got.text)

    def test_no_question_after_it(self):
        self.make({**YT, "files": ["Downloads/Lease a.pdf", "Downloads/Lease b.pdf"]})
        stop, _ = self.on("launch")
        got = self.do("open", {"items": [{"kind": "app", "name": "paint"},
                                         {"kind": "file", "name": "lease"}]}, "open", cancel=stop)
        self.assertFalse(got.ask, got.text)

    def test_moving_and_moving_back(self):
        items = {"items": [{"id": f"w{i}", "to": "minimise"} for i in (1, 2, 3)]}
        self.make(self.WORK)
        stop, calls = self.on("place", 2)
        got = self.do("arrange", items, "minimise everything but the last one", cancel=stop)
        self.assertEqual((len(calls), sum(w.minimized for w in self.pc.windows)), (2, 2))
        self.assertIn("2 of 3 moved. Left as it was: ", got.text)
        self.make(self.WORK)
        back = self.do("arrange", items, "minimise everything but the last one").undo
        stop, calls = self.on("put_back")
        got = back(stop)
        self.assertEqual((len(calls), sum(w.minimized for w in self.pc.windows)), (1, 2))
        self.assertIn("1 of 3 put back", got.text)

    def test_taking_back(self):
        self.make(self.WORK)
        shut = self.do("close", {"ids": ["w2", "w3", "w4"]}, "tidy up").go()
        stop, calls = self.on("reopen")
        got = shut.undo(stop)
        self.assertEqual(len(calls), 1)
        self.assertIn("1 of 3 brought back", got.text)
        self.make(YT)
        opened = self.do("open", {"items": [{"kind": "app", "name": n} for n in ("calculator", "paint")]},
                         "open calculator and paint")
        stop, calls = self.on("close_window")
        self.assertIn("1 of 2 closed", opened.undo(stop).text)
        self.assertEqual(len(calls), 1)

    def test_said_twice_and_then_the_next_order(self):
        """The second "terminate", and an order right after it, never set the old one going."""
        self.make(self.WORK)
        asked = self.do("close", {"ids": [f"w{i}" for i in range(1, 6)]}, "tidy up")
        stop, real = threading.Event(), self.pc.close_window

        def close(w):
            stop.set()
            stop.set()
            other = threading.Thread(target=self.do, args=("volume", {"level": 30}, "volume 30"),
                                     kwargs={"cancel": threading.Event()})
            other.start()                        # beside it, with a "terminate" of its own
            other.join(5)
            return real(w)
        self.pc.close_window = close
        got = asked.go(stop)
        self.assertEqual((len(got.closed), self.pc.level), (1, 30))
        self.assertFalse(asked.go(stop).ok)
        self.assertEqual(len(self.ids()), 4)
        self.assertEqual(self.world._acting, 0)

    def test_one_beside_it_stops_alone(self):
        self.make(self.WORK)
        asked, real = self.do("close", {"ids": ["w2", "w3", "w4"]}, "tidy up"), self.pc.close_window
        dead = threading.Event()
        dead.set()

        def close(w):
            t = threading.Thread(target=self.do, args=("volume", {"level": 9}, "x"), kwargs={"cancel": dead})
            t.start()
            t.join(5)
            return real(w)
        self.pc.close_window = close
        self.assertTrue(asked.go(threading.Event()).ok)
        self.assertNotEqual(self.pc.level, 9)

    def test_nothing_at_all_is_done_after_it(self):
        """Every tool: once the event is set in the middle of a look, no method that acts runs."""
        acts = ("launch", "close_window", "close_tab", "show_tab", "bring", "place", "put_back", "reopen",
                "media", "play", "play_tab", "volume", "mute", "search", "timer")
        for name, args in (("open", {"items": [{"kind": "app", "name": "paint"}]}), ("switch", {"id": "t4"}),
                           ("close", {"ids": ["t4"]}), ("arrange", {"items": [{"id": "t4", "to": "left"}]}),
                           ("media", {"do": "pause"}), ("media", {"do": "play", "id": "t4"}),
                           ("play", {"query": "lo-fi"}), ("volume", {"level": 5}), ("volume", {"mute": True}),
                           ("search", {"query": "rain"}), ("timer", {"do": "set", "minutes": 5})):
            with self.subTest(name=name, args=args):
                self.make(YT)
                called = []
                for a in acts:
                    setattr(self.pc, a, lambda *x, _a=a, **k: called.append(_a))
                stop = threading.Event()
                self.world._as_he_spoke = lambda said: (stop.set(), (self.world._state, []))[1]
                got = self.do(name, args, "close the news tab", cancel=stop)
                self.assertEqual((called, got.ok), ([], False))
                self.assertIn("Stopped", got.text)


class Memory(Base):
    def test_bring_back_what_it_closed_and_what_he_closed(self):
        self.make(YT)
        self.do("close", {"ids": ["t3"]}, "close the lo-fi tab")
        got = self.do("reopen", {}, "bring back the one I just closed")
        self.assertTrue(got.ok, got.text)
        self.assertIn("Lo-fi", [t.title for t in self.world.snapshot().tabs])
        self.pc.he("close", "w3")
        self.world.snapshot()
        self.assertTrue(self.do("reopen", {}, "bring back the one I just closed").ok)
        self.assertIn("notepad.exe", [w.exe for w in self.world.snapshot().windows])

    def test_nothing_was_closed(self):
        self.make(YT)
        self.assertFalse(self.do("reopen", {}, "bring it back").ok)

    def test_where_he_was_before(self):
        self.make(YT)
        self.pc.he("front", "w3")
        self.world.snapshot()
        self.do("open", {"items": [{"kind": "app", "name": "calculator"}]}, "open calculator")
        s = self.world.snapshot()
        self.assertEqual(s.before[0], "w3")      # not a stop Jarvis made on the way
        self.assertIn("w3", s.text())

    def test_the_one_it_opened_first(self):
        self.make(YT)
        a = self.do("open", {"items": [{"kind": "app", "name": "calculator"}]}, "open calculator")
        b = self.do("open", {"items": [{"kind": "app", "name": "paint"}]}, "same for paint")
        self.assertEqual(self.world.snapshot().opened, a.opened + b.opened)

    def test_remember_this_tab(self):
        self.make(YT)
        self.do("mark", {"id": "t2", "name": "mail"}, "remember this tab")
        self.do("switch", {"id": "t4"}, "open the news")
        s = self.world.snapshot()
        self.assertEqual(s.marks, {"mail": "t2"})
        self.assertIn("mail", s.text())
        self.pc.he("close", "t2")
        self.assertEqual(self.world.snapshot().marks, {})

    def test_the_local_lane_is_remembered_too(self):
        self.make(YT)
        got = self.world.outside(lambda: self.pc.launch("app", "calculator", False))
        self.assertTrue(got.ok)
        self.assertEqual(self.world.snapshot().opened, got.opened)
        self.assertFalse(self.do("close", {"ids": got.opened}, "close it").ask)

        def broken():
            raise RuntimeError("no such app")
        self.assertFalse(self.world.outside(broken).ok)


class NeverSaidWhenNotTrue(Base):
    def test_nothing_came(self):
        self.make(YT)
        self.pc.deaf.add("paint")
        got = self.do("open", {"items": [{"kind": "app", "name": "calculator"},
                                         {"kind": "app", "name": "paint"}]}, "open calculator and paint")
        self.assertFalse(got.ok)
        self.assertTrue(got.unsure)              # it may still come: not to be started twice
        self.assertEqual(len(got.opened), 1)     # the one that did come is still told
        self.assertIn("paint", got.text.lower())

    def test_a_window_that_doesnt_come_up_or_move(self):
        self.make(YT)
        self.pc.stuck.add("w3")
        self.assertFalse(self.do("switch", {"id": "w3"}, "switch to notepad").ok)
        got = self.do("arrange", {"items": [{"id": "w1", "to": "left"}, {"id": "w3", "to": "right"}]},
                      "brave left and notepad right")
        self.assertFalse(got.ok)
        self.assertEqual(self.pc.by_id("w1").side, "left")

    def test_a_tool_that_breaks(self):
        self.make(YT)
        self.pc.volume = None                    # not callable
        with self.assertLogs("jarvis", "ERROR"):
            self.assertFalse(self.do("volume", {"level": 30}, "volume 30").ok)
        self.assertFalse(self.do("dance", {}, "dance").ok)


class Undo(Base):
    def test_arrange_and_volume_and_open(self):
        self.make(YT)
        for name, args, seen in (
                ("arrange", {"items": [{"id": "w3", "to": "right"}]}, lambda: self.pc.by_id("w3").side),
                ("volume", {"level": 80}, lambda: self.pc.level),
                ("open", {"items": [{"kind": "app", "name": "paint"}]}, self.ids)):
            before = seen()
            got = self.do(name, args, "do it")
            self.assertTrue(got.ok, got.text)
            self.assertNotEqual(seen(), before)
            got.undo()
            self.assertEqual(seen(), before, name)


class HisOwnTabsStay(Base):
    """The way back from opening something never closes what he opened in it since."""
    WORD = {"windows": [{"id": "w1", "exe": "winword.exe", "title": "Rota.docx - Word", "front": True}], "tabs": []}

    def opened(self):
        self.make(self.WORD)
        got = self.do("open", {"items": [{"kind": "app", "name": "brave"}]}, "open brave")
        self.assertTrue(got.ok, got.text)
        return got, next(w for w in self.pc.windows if w.exe == "brave.exe")

    def test_brave_with_his_tabs_stays_open_and_he_is_told(self):
        got, win = self.opened()
        self.pc._add_tab(win, "ferry.example", "Ferry times")
        self.pc._add_tab(win, "recipes.example", "Dal")
        back = got.undo()
        self.assertFalse(back.ok)
        self.assertIn("2 tabs", back.text)
        self.assertIn(win, self.pc.windows)
        self.assertEqual(len([t for t in self.pc.tabs if t.site.endswith("example")]), 2)

    def test_brave_as_it_came_closes(self):
        got, win = self.opened()
        self.assertTrue(got.undo().ok)
        self.assertNotIn(win, self.pc.windows)


class AProgramFromAnAddress(Base):
    def open(self, *names, words="open the first link"):
        self.make(YT)
        return self.do("open", {"items": [{"kind": "address", "name": n} for n in names]}, words)

    def test_it_asks_and_goes_after_his_ok(self):
        for url in ("https://files.example.org/Setup-3.1.exe", "files.example.org/get?file=Player%20x64.msi",
                    "https://files.example.org/statement.pdf.exe#page=2", "https://files.example.org/photos.zip",
                    "https://files.example.org/form.docm"):
            n = 0
            got = self.open(url)
            n = len(self.pc.tabs)
            self.assertTrue(got.ask and got.step and got.step.kind == "B", (url, got))
            self.assertIn("files.example.org", got.ask)
            self.assertEqual(n, len(YT["tabs"]), url)
            self.assertTrue(got.go().ok, url)
            self.assertEqual(len(self.pc.tabs), n + 1, url)

    def test_pages_and_ordinary_files_open_at_once(self):
        for url in ("https://files.example.org/menu.pdf", "example.org",
                    "https://en.wikipedia.org/wiki/Cmd.exe", "https://github.com/a/b/blob/main/run.ps1",
                    "https://www.google.com/search?q=setup.exe", "https://files.example.org/index.html"):
            got = self.open(url)
            self.assertEqual((got.ok, got.ask), (True, ""), (url, got.text))

    def test_the_rest_opens_and_the_program_is_named(self):
        got = self.open("https://files.example.org/menu.pdf", "https://files.example.org/Setup-3.1.exe")
        self.assertEqual((got.ok, got.ask), (False, ""))
        self.assertIn("Not opened: Setup-3.1.exe", got.text)
        self.assertEqual(len(self.pc.tabs), len(YT["tabs"]) + 1)


class EveryTimerIsNamed(Base):
    def test_a_second_one_says_both_and_the_first_only_itself(self):
        self.make(YT)
        one = self.do("timer", {"do": "set", "minutes": 12}, "set a timer for twelve minutes")
        self.assertNotIn("Set now", one.text)
        two = self.do("timer", {"do": "remind", "minutes": 4, "text": "turn the rice off"},
                      "remind me in four minutes to turn the rice off")
        self.assertEqual(len(self.pc.timers()), 2)
        self.assertIn("Set now", two.text)
        for t in self.pc.timers():
            self.assertIn(t, two.text)


TWO = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Thesis", "front": True},
                   {"id": "w2", "exe": "brave.exe", "title": "Songs"}],
       "tabs": [{"id": "t5", "win": "w1", "pos": 1, "site": "youtube", "title": "Alpha"},
                {"id": "t6", "win": "w1", "pos": 2, "site": "wikipedia", "title": "Thesis", "showing": True},
                {"id": "t7", "win": "w1", "pos": 3, "site": "youtube", "title": "Beta"},
                {"id": "t8", "win": "w2", "pos": 1, "site": "youtube", "title": "Gamma", "showing": True}]}
EXCELS = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Weather", "front": True},
                      {"id": "w2", "exe": "excel.exe", "title": "Budget home.xlsx - Excel"},
                      {"id": "w3", "exe": "excel.exe", "title": "Budget office.xlsx - Excel"},
                      {"id": "w4", "exe": "CalculatorApp.exe", "title": "Calculator"}],
          "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "weather.example", "title": "Weather",
                    "showing": True}]}


class TheRightOne(Base):
    """Which one he means, by number and by either hearing."""

    def asks(self, world, id_, words, *before, **kw):
        self.make(world)
        d = self.world.run("close", {"ids": [id_]}, said(words, *before, **kw), threading.Event())
        self.assertEqual(id_ in self.ids(), bool(d.ask), d.text)
        return bool(d.ask)

    def test_numbers_follow_the_list_also_after_a_switch(self):
        self.make(TWO)
        nth = lambda: {t.id: t.nth for t in self.world.snapshot().tabs if t.of > 1}
        self.assertEqual(nth(), {"t5": 1, "t7": 2, "t8": 3})
        self.do("switch", {"id": "w2"})
        self.assertEqual(nth(), {"t8": 1, "t5": 2, "t7": 3})
        text = self.world.snapshot().text()
        self.assertLess(text.index("YouTube 1 of 3"), text.index("YouTube 2 of 3"))

    def test_his_number_and_the_id_must_agree(self):
        for words in ("close the first youtube", "close the first one of the youtube tabs"):
            self.assertFalse(self.asks(TWO, "t5", words), words)
            self.assertTrue(self.asks(TWO, "t8", words), words)
        self.assertTrue(self.asks(TWO, "t5", "close the last youtube tab"))
        self.assertFalse(self.asks(TWO, "t8", "close the last youtube tab"))

    def test_either_hearing_counts_and_a_clash_asks(self):
        self.assertFalse(self.asks(EXCELS, "w4", "clothes calculator"))
        self.assertFalse(self.asks(EXCELS, "w4", "close the calculated", alt="close the calculator"))
        self.assertTrue(self.asks(TWO, "t5", "close the first youtube", alt="close the third youtube"))

    def test_two_that_fit_are_asked(self):
        self.assertTrue(self.asks(EXCELS, "w3", "close the excel"))
        self.assertFalse(self.asks(EXCELS, "w3", "close the office one"))
        self.assertFalse(self.asks(EXCELS, "w3", "close the budget one, not the home"))
        self.assertTrue(self.asks(EXCELS, "w2", "close the budget one, not the home"))

    def test_what_he_just_opened_or_went_to(self):
        self.make(EXCELS)
        self.do("switch", {"id": "w2"}, "open the home budget")
        self.assertTrue(self.do("close", {"ids": ["w2"]}, "ok hata do", "open the home budget").ok)

    def turn(self, world, words, *steps, **kw):
        """Several steps for one thing he said, as the core runs them. The last one's Done."""
        self.make(world)
        his = said(words, **kw)
        for name, args in steps:
            d = self.world.run(name, args, his, threading.Event())
        return d

    def test_this_is_what_was_in_front_when_he_spoke(self):
        goa = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Flights", "front": True},
                           {"id": "w2", "exe": "notepad.exe", "title": "list - Notepad"},
                           {"id": "w3", "exe": "mspaint.exe", "title": "Paint"}],
               "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "docs", "title": "Goa plan"},
                        {"id": "t2", "win": "w1", "pos": 2, "site": "flyzy.example", "title": "Flights",
                         "showing": True},
                        {"id": "t3", "win": "w1", "pos": 3, "site": "news.example", "title": "Today"}]}
        words = "ok then close this and tell me what dates I had in the goa plan"
        go, shut = ("switch", {"id": "t1"}), lambda i: ("close", {"ids": [i]})
        for steps in ((go, shut("t2")), (shut("t2"), go)):
            d = self.turn(goa, words, *steps)
            self.assertTrue(d.ok, d.text)
            self.assertNotIn("t2", self.ids())
            self.assertIn("t1", self.ids())
        # What came to the front since is not "this", also when "this" is gone.
        for steps in ((("switch", {"id": "t3"}), shut("t3")), (shut("t2"), ("switch", {"id": "t3"}), shut("t3"))):
            self.assertTrue(self.turn(goa, "close this and see what is new", *steps).ask)
            self.assertIn("t3", self.ids())
        # A window.
        win = copy.deepcopy(goa)
        win["windows"][0]["front"], win["windows"][1]["front"] = False, True
        for steps in ((("switch", {"id": "w3"}), shut("w2")), (shut("w2"), ("switch", {"id": "w3"}))):
            self.assertTrue(self.turn(win, "close this and show me my drawing", *steps).ok)
            self.assertNotIn("w2", self.ids())
        self.assertTrue(self.turn(win, "close this and show me my drawing", ("switch", {"id": "w3"}),
                                  shut("w3")).ask)

    def test_it_is_what_was_last_touched_when_he_spoke(self):
        self.make(EXCELS)
        self.do("switch", {"id": "w2"}, "show me the home budget")
        his = said("close it and go to the weather")
        self.assertTrue(self.world.run("switch", {"id": "t1"}, his, None).ok)
        self.assertTrue(self.world.run("close", {"ids": ["w2"]}, his, None).ok)
        self.assertNotIn("w2", self.ids())

    def test_he_went_elsewhere_himself_before_the_first_step(self):
        for id_, asks in (("t6", False), ("t8", True)):
            self.make(TWO)
            w = self.world.snapshot().get("w1")
            rec = {"ok": True, "hwnd": w.hwnd, "tab": None}
            self.pc.he("front", "w2")
            d = self.world.run("close", {"ids": [id_]}, said("close this", front0=rec), None)
            self.assertEqual(bool(d.ask), asks, d.text)

    def test_places_count_as_he_saw_them(self):
        self.make(TWO)
        his = said("close the first and the third tab")
        for i in ("t5", "t7"):
            self.assertFalse(self.world.run("close", {"ids": [i]}, his, None).ask)
        self.assertEqual(self.ids() & {"t5", "t6", "t7", "t8"}, {"t6", "t8"})

    def test_a_window_keeps_its_number(self):
        self.make(EXCELS)
        line = lambda: [x.split(":")[0] for x in self.world.snapshot().text().splitlines()
                        if " Excel " in x and x.startswith("w")]
        self.assertEqual(sorted(line()), ["w2 Excel 1 of 2", "w3 Excel 2 of 2"])
        self.do("switch", {"id": "w3"})
        self.assertEqual(line(), ["w3 Excel 2 of 2", "w2 Excel 1 of 2"])
        self.assertEqual(self.world.front_id(), "w3")
        self.pc.windows[0].hwnd += 9000          # a dialog nobody has read yet
        self.assertEqual(self.world.front_id(), "?")


class Files(Base):
    def test_a_fetched_file_keeps_its_id_when_renamed(self):
        self.make({"windows": [], "files": ["C:\\Users\\me\\Downloads\\notes (1).pdf"]})
        old, new = (rf"C:\Users\me\Downloads\{n}.pdf" for n in ("notes (1)", "final"))
        fid = self.world.file_id(old)
        self.assertEqual(self.world.file_id(old.upper()), fid)
        self.pc.files[0]["path"] = new
        self.assertEqual(self.world.file_id(new, was=old), fid)
        self.assertEqual((self.world.file_path(fid), self.world.file_path("f99")), (new, ""))
        self.assertIn(f'{fid} "final.pdf"', self.world.snapshot().text())
        self.assertTrue(self.do("open", {"items": [{"kind": "file", "name": fid}]}, "open it").ok)
        self.assertEqual(self.pc.log[-1], ("open", "file", new))

    def test_what_may_be_opened(self):
        for name in ("a.jpg", "a.HEIC", "a.webp", "a.rtf", "a.odt", "a.ods", "a.pdf", "a.b.docx", "a.ics", "a.heif"):
            self.assertEqual(cw.why_ask("C:\\d\\" + name, True), "", name)
        for name in ("a.exe", "a.pdf.exe", "a.jpg.lnk", "a.iso", "a.zip", "a.html", "a.svg", "a.xlsm", "a.docm", "a.xyz", "a\u202efdp.exe",
                     "a", "a.pdf.", "a.exe ", "a.txt:b.pdf"):
            self.assertTrue(cw.why_ask("C:\\d\\" + name, True), name)
        self.assertTrue(cw.why_ask("C:\\d\\a.jpg"))        # not one of his files by id
        self.make({"windows": [], "files": ["C:\\d\\setup.exe"]})
        d = self.do("open", {"items": [{"kind": "file", "name": self.world.file_id("C:\\d\\setup.exe")}]},
                    "open it")
        self.assertFalse(d.ok)
        self.assertIn("a program", d.ask)        # 2026-12-22, message 334: asked, not refused
        self.assertEqual([x for x in self.pc.log if x[0] == "open"], [])

    FILES = {"files": [{"path": "Downloads/notes.pdf", "size": 10, "days": 3},
                       {"path": "Documents/notes.pdf", "size": 12, "days": 1},
                       {"path": "Documents/plan a.txt"}, {"path": "Documents/plan b.txt"},
                       {"path": "Downloads/movie.mkv", "size": 9000, "days": 1}]}

    def test_the_biggest_in_downloads(self):
        self.make(self.FILES)
        got = self.do("open", {"items": [{"kind": "folder", "name": "downloads"},
                                         {"kind": "file", "folder": "downloads", "pick": "biggest"}]},
                      "open my downloads and the biggest file in it")
        self.assertTrue(got.ok, got.text)
        self.assertIn("movie.mkv", got.text)

    def test_two_that_fit_the_same_are_asked(self):
        self.make(self.FILES)
        got = self.do("open", {"items": [{"kind": "file", "name": "plan"}]}, "open the plan file")
        self.assertEqual((got.ok, got.need), (False, "choice"))
        self.assertIn("plan b.txt", got.ask)
        self.assertEqual(self.pc.log, [])

    PAPER = {"windows": [{"id": "w1", "exe": "brave.exe", "title": "Moodle", "front": True},
                         {"id": "w2", "exe": "winword.exe", "title": "Term paper v2.docx - Word", "saved": False},
                         {"id": "w3", "exe": "winword.exe", "title": "Ethics essay.docx  -  Read-Only - Word"},
                         {"id": "w4", "exe": "notepad.exe", "title": "*todo - Notepad", "minimized": True}],
             "tabs": [{"id": "t1", "win": "w1", "pos": 1, "site": "moodle.example.edu", "showing": True,
                       "title": "Moodle: term paper brief"},
                      {"id": "t2", "win": "w1", "pos": 2, "site": "youtube", "title": "How to budget"},
                      {"id": "t3", "win": "w1", "pos": 3, "site": "", "title": "Pricing_reading.pdf"},
                      {"id": "t4", "win": "w1", "pos": 4, "site": "docs", "title": "Reading group"}],
             "files": [{"path": "Documents/Term paper v1.docx", "days": 9},
                       {"path": "Documents/Budget old.xlsx", "days": 90},
                       {"path": "Documents/Budget 2027.xlsx", "days": 2},
                       {"path": "Documents/Budget.pdf", "days": 400},
                       {"path": "Downloads/Pricing reading.pdf", "days": 1},
                       {"path": "Documents/todo.txt", "days": 1}]}

    def file(self, name, **kw):
        self.make(self.PAPER)
        d = self.do("open", {"items": [{"kind": "file", "name": name, **kw}]}, f"open {name}")
        return d, [x[2] for x in self.pc.log if x[0] == "open"]

    def test_one_already_open_is_the_one_he_means(self):
        for name, id_ in (("term paper", "w2"), ("my Term Paper.docx", "w2"), ("ethics essay", "w3"),
                          ("todo", "w4"), ("pricing reading", "t3"), ("reading group", "t4")):
            d, launched = self.file(name)
            self.assertTrue(d.ok, d.text)
            self.assertEqual((launched, d.changed, d.opened), ([], [id_], []), name)
            self.assertEqual(self.world.snapshot().looking_at(), id_)
            self.assertIn("already open", d.text)
            d.undo()
            self.assertEqual(self.world.snapshot().looking_at(), "t1")

    def test_what_he_names_exactly_or_wants_anew_comes_from_the_disk(self):
        for name, kw in (("term paper v1", {}), ("term paper", {"new": True}),
                         ("term paper", {"folder": "documents"}), ("term paper.pdf", {})):
            d, launched = self.file(name, **kw)
            self.assertNotIn("w2", d.changed, name)
            if not name.endswith("pdf"):
                self.assertEqual(launched, ["Documents/Term paper v1.docx"])
        d, launched = self.file("budget")        # the video about budgets is not a file of his
        self.assertEqual(launched, ["Documents/Budget.pdf"])
        d, launched = self.file("the")
        self.assertNotIn("already open", d.text)

    def test_of_several_the_newest_and_the_others_are_named(self):
        self.make({**self.PAPER, "files": [
            {"path": "Documents/Lab report v1.docx", "days": 40}, {"path": "Downloads/Lab report v3.docx", "days": 1},
            {"path": "Documents/Lab report v2.docx", "days": 9}]})
        d = self.do("open", {"items": [{"kind": "file", "name": "lab report"}]}, "open my lab report")
        self.assertTrue(d.ok, d.text)
        self.assertEqual(self.pc.log[-1][2], "Downloads/Lab report v3.docx")
        self.assertRegex(d.text, r'v3\.docx" \(w\d+\), the newest; Lab report v2\.docx and '
                                 r'Lab report v1\.docx are there too\.')
        d = self.do("open", {"items": [{"kind": "file", "name": "lab report v1"}]}, "open lab report v1")
        self.assertEqual(self.pc.log[-1][2], "Documents/Lab report v1.docx")
        self.assertNotIn("newest", d.text)

    def test_two_open_that_fit_the_one_he_looks_at_and_the_other_named(self):
        self.make({"windows": [{"id": "w1", "exe": "winword.exe", "title": "Term paper v1.docx - Word"},
                               {"id": "w2", "exe": "winword.exe", "title": "Term paper v2.docx - Word",
                                "front": True}]})
        d = self.do("open", {"items": [{"kind": "file", "name": "term paper"}]}, "open my term paper")
        self.assertEqual(d.changed, ["w2"])
        self.assertRegex(d.text, r"also open: .*\(w1\)")

    def test_two_things_at_once_one_of_them_open(self):
        self.make(self.PAPER)
        d = self.do("open", {"items": [{"kind": "file", "name": "term paper"},
                                       {"kind": "app", "name": "calculator"}]}, "my term paper and calculator")
        self.assertTrue(d.ok, d.text)
        self.assertEqual((len(d.opened), d.changed[0]), (1, "w2"))

    def test_the_list_of_files_tells_what_is_open(self):
        self.make(self.PAPER)
        d = self.do("find_files", {"name": "term paper"}, "find my term paper")
        self.assertIn("Term paper v1.docx", d.text)
        self.assertRegex(d.text, r"[Oo]pen already: .*w2")

    def test_of_two_copies_the_newest(self):
        self.make(self.FILES)
        self.assertTrue(self.do("open", {"items": [{"kind": "file", "name": "notes"}]}, "open notes").ok)
        self.assertEqual(self.pc.log, [("open", "file", "Documents/notes.pdf")])


class Speed(unittest.TestCase):
    class SlowPC(fake_world.FakePC):
        sync = False
        wait = 0.6

        def clock(self):
            return time.monotonic()

        def sleep(self, s):
            time.sleep(s)

        def read(self):
            time.sleep(self.wait)
            return super().read()

    def test_a_slow_windows_never_holds_the_request(self):
        pc = self.SlowPC(YT)
        world = cw.World(pc=pc)
        t0 = time.monotonic()
        world.begin()
        self.assertLess(time.monotonic() - t0, 0.1)
        s = world.snapshot(0.05)
        self.assertLess(time.monotonic() - t0, 0.3)
        self.assertEqual(s.windows, [])
        s = world.snapshot(3)
        self.assertEqual(len(s.windows), 3)
        pc.wait = 0
        t0 = time.monotonic()
        for _ in range(20):
            world.snapshot()
        self.assertLess((time.monotonic() - t0) / 20, 0.08)

    def test_watching_reads_only_when_the_front_changed(self):
        pc = self.SlowPC(YT)
        pc.wait, reads = 0, []
        read = pc.read
        pc.read = lambda: (reads.append(1), read())[1]
        world = cw.World(pc=pc)
        world.watch(0.02)
        self.addCleanup(world.stop)
        time.sleep(0.4)
        self.assertEqual(len(reads), 1)
        pc._front(pc.windows[-1])
        end = time.monotonic() + 3
        while len(reads) < 2 and time.monotonic() < end:
            time.sleep(0.02)
        world.stop()
        self.assertEqual(len(reads), 2)


class NextLook(unittest.TestCase):
    """What Jarvis just changed shows in the very next snapshot, with the caches of the real PC."""

    def setUp(self):
        self.pc = Speed.SlowPC(dict(YT, playing={"where": "Spotify", "title": "Kesariya"}, volume=60))
        self.pc.wait = 0
        self.world = cw.World(pc=self.pc)
        self.world.snapshot(3)
        time.sleep(0.05)                         # the slow reader's first answer is in
        self.world.snapshot(3)

    def do(self, name, args, words="", forget=True):
        d = self.world.run(name, args, said(words), None)
        if forget:
            self.world.forget()                  # as the core does after every step
        return d, self.world.snapshot()

    def test_the_volume_and_its_way_back(self):
        self.assertEqual(self.world.snapshot().slow.volume, 60)
        for forget in (True, False):
            d, s = self.do("volume", {"level": 50}, forget=forget)
            self.assertEqual(s.slow.volume, 50)
            self.assertIn("50", s.text())
            d.undo()
            self.assertEqual(self.world.snapshot().slow.volume, 60)
        d, s = self.do("volume", {"mute": True})
        self.assertTrue(s.slow.muted)
        d.undo()
        self.assertFalse(self.world.snapshot().slow.muted)

    def test_an_older_read_that_ends_later_counts_for_nothing(self):
        slow, gate, inside = self.pc.slow, threading.Event(), threading.Event()

        def late():
            got = slow()
            if threading.current_thread().name == "control-world-slow":
                inside.set()
                gate.wait(5)
            return got
        self.pc.slow = late
        self.world._slow_at = -1e9
        time.sleep(cw.FRESH_S + 0.05)
        self.world.snapshot(3)
        self.assertTrue(inside.wait(2))
        self.do("volume", {"level": 50})
        gate.set()
        time.sleep(0.1)
        self.assertEqual(self.world.snapshot().slow.volume, 50)

    def test_a_window_read_from_before_counts_for_nothing(self):
        read, gate, inside = self.pc.read, threading.Event(), threading.Event()

        def late():
            got = read()
            if not inside.is_set():
                inside.set()
                gate.wait(5)
            return got
        self.pc.read = late
        self.world.begin()
        self.assertTrue(inside.wait(2))
        self.pc.tabs[:] = [t for t in self.pc.tabs if t.id != "t3"]     # the hands closed it
        self.world.forget()
        threading.Timer(0.15, gate.set).start()
        self.assertEqual(len(self.world.snapshot().tabs), 3)

    def test_windows_tabs_timers_and_what_plays(self):
        d, s = self.do("switch", {"id": "w3"}, "go to my notes")
        self.assertEqual(s.front, "w3")
        d.undo()
        self.assertEqual(self.world.snapshot().front, "w1")
        d, s = self.do("open", {"items": [{"kind": "app", "name": "calculator"}]}, "open calculator")
        self.assertTrue(any(w.app == "Calculator" for w in s.windows))
        d.undo()
        self.assertFalse(any(w.app == "Calculator" for w in self.world.snapshot().windows))
        d, s = self.do("close", {"ids": ["w3"]}, "close the notepad")
        self.assertIsNone(s.get("w3"))
        d, s = self.do("arrange", {"items": [{"id": "w2", "to": "left"}]}, "word on the left")
        self.assertEqual(s.get("w2").side, "left")
        d.undo()
        self.assertNotEqual(self.world.snapshot().get("w2").side, "left")
        d, s = self.do("timer", {"do": "set", "minutes": 5}, "five minutes")
        self.assertEqual(len(s.timers), 1)
        d.undo()
        self.assertEqual(self.world.snapshot().timers, [])
        d, s = self.do("media", {"do": "pause"}, "pause")
        self.assertEqual((s.slow.playing, len(s.slow.paused)), ([], 1))
        d.undo()
        self.assertEqual(len(self.world.snapshot().slow.playing), 1)

    def test_what_the_hands_or_a_local_lane_did(self):
        self.pc.tabs[:] = [t for t in self.pc.tabs if t.id != "t3"]
        self.world.forget()
        self.assertIsNone(self.world.snapshot().get("t3"))
        self.pc.level = 20
        self.world.forget()
        self.assertEqual(self.world.snapshot().slow.volume, 20)

        def go():
            self.pc.playing = None
        self.world.outside(go, 0.05)
        self.assertEqual(self.world.snapshot().slow.playing, [])

    def test_windows_still_tells_of_the_music_of_a_closed_tab(self):
        self.pc.playing = {"where": "YouTube", "title": "Lo-fi"}
        self.world.forget()
        self.assertEqual(len(self.world.snapshot().slow.playing), 1)
        slow, close = self.pc.slow, self.pc.close_tab
        until = [0.0]

        def shut(t):
            until[0] = time.monotonic() + 0.2
            return close(t)

        def lags():
            got = slow()
            got.playing = ["YouTube (Lo-fi)"] if time.monotonic() < until[0] else []
            return got
        self.pc.close_tab, self.pc.slow = shut, lags
        _, s = self.do("close", {"ids": ["t3"]}, "close the lo-fi tab")
        self.assertEqual(s.slow.playing, [])

    def test_a_read_that_fails_doesnt_spin(self):
        tries = []

        def bad():
            tries.append(1)
            raise OSError("gone")
        self.pc.read = bad
        self.world.forget()
        with self.assertLogs("jarvis", "ERROR"):
            self.assertTrue(self.world.snapshot().stale)
        self.assertLessEqual(len(tries), 4)

    def test_no_second_read_after_its_own_step(self):
        self.do("switch", {"id": "w3"}, "my notes")
        reads, read = [], self.pc.read
        self.pc.read = lambda: (reads.append(1), read())[1]
        self.do("volume", {"level": 30})
        self.assertLessEqual(len(reads), 1)      # the look before it

    def test_a_pc_that_hangs_says_the_list_is_old(self):
        self.pc.wait = 0.5
        self.world.forget()
        with mock.patch.object(cw, "CHANGED_WAIT_S", 0.1):
            t0 = time.monotonic()
            text = self.world.snapshot().text()
        self.assertLess(time.monotonic() - t0, 0.4)
        self.assertIn("before the last step", text)


class TheFakeScreen(unittest.TestCase):
    """As strict as jarvis/control_see.py: a talk that passes here must not lean on more."""

    def test_only_what_shows_is_read(self):
        w = copy.deepcopy(TWO)
        w["windows"].append({"id": "w3", "exe": "notepad.exe", "title": "list - Notepad", "minimized": True})
        w["windows"].append({"id": "w4", "exe": "whatsapp.exe", "title": "WhatsApp"})
        w["tabs"].append({"id": "t9", "win": "w2", "pos": 2, "site": "gmail", "title": "Inbox"})
        w["pages"] = {k: "secret words" for k in ("t5", "t6", "t9", "w3", "w4")}
        world, see, _, pc = fake_world.make(w)
        stop = threading.Event()
        for name, args in (("look", {}), ("elements", {}), ("find", {"text": "secret"})):
            for id_, why in (("t5", "isn't showing"), ("w3", "minimized"), ("w4", "don't read"),
                             ("t77", "no t77")):
                d = see.run(name, {**args, "window": id_}, said(""), stop)
                self.assertFalse(d.ok)
                self.assertIn(why, d.text)
        self.assertIn("secret", see.run("look", {}, said(""), stop).text)
        world.run("switch", {"id": "t9"}, said("my mail"), stop)
        self.assertIn("don't read", see.run("look", {"what": "picture"}, said(""), stop).text)

    def test_parts_and_the_picture(self):
        w = copy.deepcopy(TWO)
        w["pages"] = {"t6": "\n".join(f"line {i} " + "x" * 90 for i in range(120))}
        _, see, _, _ = fake_world.make(w)
        look = lambda **a: see.run("look", a, said(""), threading.Event())
        self.assertIn("Part 1 of 2", look().text)
        self.assertNotIn("line 119", look().text)
        self.assertIn("line 119", look(part=2).text)
        self.assertFalse(look(part=3).ok)
        self.assertNotIn("line 40 ", look(what="picture").text)
        self.assertFalse(look(what="video").ok)

    def made(self, front):
        """A chat, a note and a form, with the real asking rules."""
        _, see, hands, pc = fake_world.make({
            "windows": [{"id": "w1", "exe": "brave.exe", "title": "Club form - Brave", "front": front == "w1"},
                        {"id": "w2", "exe": "whatsapp.exe", "title": "WhatsApp", "front": front == "w2"},
                        {"id": "w3", "exe": "notepad.exe", "title": "trip - Notepad", "front": front == "w3"}],
            "tabs": [{"id": "t1", "win": "w1", "site": "clubform.example", "title": "Club form", "showing": True}],
            "pages": {"w2": "Sana Virk\nSana: when do you reach?", "w3": "Tent", "t1": "Join the club"},
            "elements": {"t1": [{"id": "e1", "label": "City", "role": "edit", "value": "Surat"},
                                {"id": "e2", "label": "Lunch", "role": "checkbox"}]}})
        stop = threading.Event()
        do = lambda part, tool, words, **a: part.run(tool, a, said(words), stop)
        return see, hands, pc, do

    def test_what_was_typed_can_be_read_back(self):
        see, hands, pc, do = self.made("w3")
        self.assertTrue(do(hands, "type_text", "write two torches", text="two torches").ok)
        self.assertIn("Tent\ntwo torches", do(see, "look", "read it to me").text)
        self.assertTrue(do(hands, "type_text", "write rope", text="rope").ok)
        self.assertTrue(do(hands, "rewrite", "no, write long rope", text="long rope").ok)
        self.assertIn("Tent\ntwo torches\nlong rope", do(see, "look", "read it to me").text)
        self.assertEqual([t["text"] for t in pc.typed], ["two torches", "rope", "long rope"])
        see, hands, pc, do = self.made("w1")
        self.assertIn('e1 edit "City" = "Surat"', do(see, "elements", "what is in the form").text)
        r = do(hands, "type_text", "city is Vapi", id="e1", text="Vapi")
        self.assertIn('"City" = "Vapi"', do(see, "elements", "what is in the form").text)
        r.undo()
        self.assertIn('"City" = "Surat"', do(see, "elements", "what is in the form").text)

    def test_a_message_that_went_out_stands_in_the_chat(self):
        see, hands, pc, do = self.made("w2")
        read = lambda: do(see, "look", "read my chat with Sana").text
        self.assertTrue(do(hands, "type_text", "write at half past nine", text="at half past nine").ok)
        self.assertIn("[box] Type a message: at half past nine", read())
        r = do(hands, "press_keys", "send it", keys="enter")
        self.assertIn('Send "at half past nine"', r.ask)
        self.assertNotIn("You: ", read())
        self.assertTrue(r.go().ok)
        self.assertIn("when do you reach?\nYou: at half past nine", read())
        self.assertNotIn("[box]", read())

    def test_the_save_dialog_covers_its_window(self):
        for button, left, saved in (("e91", 0, None), ("e92", 0, None), ("e93", 1, False)):
            world, see, hands, pc = fake_world.make(
                {"windows": [{"id": "w1", "exe": "winword.exe", "title": "Lease.docx - Word", "saved": False}],
                 "pages": {"w1": "Rent 9,000"}, "elements": {"w1": [{"id": "e1", "label": "Bold"}]}})
            stop, hands.asks = threading.Event(), False
            world.run("close", {"ids": ["w1"]}, said("close word"), stop)
            self.assertIn("save your changes to Lease.docx?", see.run("look", {}, said("read it"), stop).text)
            self.assertNotIn("Bold", see.run("elements", {}, said("read it"), stop).text)
            self.assertFalse(hands.run("click", {"id": "e1"}, said("bold"), stop).ok)
            self.assertTrue(hands.run("click", {"id": button}, said("that one"), stop).ok)
            self.assertEqual((len(pc.windows), pc.dialogs), (left, set()))
            if left:
                self.assertIn("Rent 9,000", see.run("look", {}, said("read it"), stop).text)


class Tools(unittest.TestCase):
    def test_names_are_unique_over_all_parts(self):
        hands = control_hands.Hands(None, None, None, desk=object())
        names = [s["name"] for s in [*cw.SPECS, *control_see.SPECS, *hands.specs(), *control_brain.CORE]]
        self.assertEqual(len(names), len(set(names)))

    def test_the_fake_parts_offer_the_real_tools_and_do_each(self):
        _, see, hands, _ = fake_world.make(fake_world.EXAMPLE)
        for part in (see, hands):
            for s in part.specs():
                self.assertTrue(hasattr(part, "_t_" + s["name"]), s["name"])


class RealPcPieces(unittest.TestCase):
    """The pure parts of control_pc.py; the rest needs Windows."""

    def setUp(self):
        from jarvis import control_pc
        self.m = control_pc

    def test_halves_come_back_as_their_side(self):
        for work in ((0, 0, 1920, 1040), (-1920, 0, 0, 1080), (1920, 40, 4480, 1440)):
            for side in ("left", "right"):
                for margin in ((0, 0, 0, 0), (7, 0, 7, 7)):
                    x, y, w, h = self.m.half(work, side, margin)
                    self.assertEqual(self.m.side_of((x, y, x + w, y + h), work), side)
            self.assertEqual(self.m.side_of(work, work), "full")
        self.assertEqual(self.m.side_of((100, 100, 700, 500), (0, 0, 1920, 1040)), "")
        self.assertEqual(self.m.side_of((0, 0, 10, 10), (0, 0, 0, 0)), "")

    def test_newest_and_biggest_in_a_real_folder(self):
        with tempfile.TemporaryDirectory() as d:
            now = time.time()
            for name, size, days in (("a.pdf", 10, 3), ("big.bin", 5000, 5), ("new.txt", 5, 0),
                                     (".hidden", 9999, 0), ("~$lock.docx", 9999, 0)):
                p = os.path.join(d, name)
                with open(p, "wb") as f:
                    f.write(b"x" * size)
                os.utime(p, (now - days * 86400 - 60,) * 2)
            os.mkdir(os.path.join(d, "folder"))
            pc = self.m.PC.__new__(self.m.PC)
            pc._folder = lambda name: d
            leaf = lambda pick, kind="any", name="": os.path.basename(
                pc.find(name, "downloads", kind, pick, now)[0]["path"])
            self.assertEqual(leaf("biggest"), "big.bin")
            self.assertEqual(leaf("newest", "file"), "new.txt")
            self.assertEqual(leaf("best", "folder"), "folder")
            self.assertEqual(pc.find("zebra", "downloads", "any", "best", now), [])
            self.assertEqual(pc.find("", "downloads", "file", "newest", now)[1]["when"], "3 days ago")
            pc._folder = lambda name: os.path.join(d, "gone")
            with self.assertRaises(cw.Problem):
                pc.find("", "downloads", "any", "newest", now)

    def test_ctrl_shift_t_only_goes_to_brave_in_front(self):
        pressed = []
        w = cw.Win(7, 1, "brave.exe", "Brave", "x")
        pc = self.m.PC.__new__(self.m.PC)
        pc.read = lambda: cw.Raw([w], [], True)
        pc.bring = lambda w: ""
        for front, count in ((99, 0), (7, 1)):
            wc = SimpleNamespace(foreground=lambda front=front: front,
                                 press=lambda *a: pressed.append(a))
            type(pc).wc, old = wc, type(pc).__dict__["wc"]
            try:
                if count:
                    pc._undo_close(7)
                else:
                    self.assertRaises(cw.Problem, pc._undo_close, 7)
            finally:
                type(pc).wc = old
            self.assertEqual(len(pressed), count)
        self.assertEqual(pressed, [(7, ["ctrl", "shift"], "t", 1)])

    def test_a_dialog_in_front_is_its_window_in_front(self):
        """Word's save dialog is no window of the list; the window under it can't come up."""
        from jarvis import livestate
        pc = self.m.PC.__new__(self.m.PC)
        up = []
        ls = SimpleNamespace(foreground=lambda: 70, bring_up=lambda h: up.append(h) or True)
        wc = SimpleNamespace(is_window=lambda h: True, pid_of=lambda h: 1)
        snap = lambda *a, **k: livestate.Snapshot(id="s", at=0, windows=[
            livestate.Window(id=f"w{h}", app="Word", exe="winword.exe", title=f"{h} - Word", screen=1,
                             minimized=True, front=False, hwnd=h, pid=1) for h in (6, 7)])
        with mock.patch.object(type(pc), "ls", ls), mock.patch.object(type(pc), "wc", wc), \
                mock.patch.object(livestate, "build", snap), mock.patch.object(pc, "_works", dict, create=True), \
                mock.patch.object(type(pc), "_owner", staticmethod(lambda h: {70: 7}.get(h, h))), \
                mock.patch.object(type(pc), "_dialog", staticmethod(lambda h: 70 if h == 7 else 0)):
            wins = pc.read().windows
            self.assertEqual([(w.hwnd, w.front) for w in wins], [(7, True), (6, False)])
            self.assertEqual([pc.asking(w) for w in wins], [True, False])
            self.assertEqual([pc.bring(w) for w in wins], ["", ""])
        self.assertEqual(up, [70, 6])            # the dialog itself, and a window as ever

    def test_terminate_ends_the_waits_and_repeats_of_the_pc_itself(self):
        w = cw.Win(7, 1, "brave.exe", "Brave", "x")
        pc = self.m.PC.__new__(self.m.PC)
        world, stop, did = cw.World(pc=pc), threading.Event(), []
        world._mine.cancel = stop
        pc.launch = lambda *a: did.append("brave starts")
        pc.bring = lambda w: did.append("bring") or ""
        pc.sleep = lambda s: stop.set()          # while it waits for Brave's window
        pc.read = lambda: cw.Raw([w] if stop.is_set() else [], [], True)
        self.assertRaises(cw.Halted, pc._undo_close, 7)
        self.assertEqual(did, ["brave starts"])

        def louder(make):
            did.append("step")
            stop.set()
            pc.plan = SimpleNamespace(label="Spotify 60% (was 50%)")
        did.clear()
        stop.clear()
        pc._go = louder
        with mock.patch("jarvis.tools.volume_app", lambda app: (["spotify.exe"], "Spotify")), \
                mock.patch.object(self.m, "_ready", lambda: None):
            self.assertEqual(pc.volume(None, 40, "spotify"), (50, 60))
        self.assertEqual(did, ["step"])


if __name__ == "__main__":
    unittest.main()
