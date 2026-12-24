"""jarvis.whichbrowser: Jarvis with whatever browser the PC has (a friend without Brave), and
nothing changed where it is Brave. A made-up Windows only: no registry, no window, no
browser, no page is ever read or opened here."""
from __future__ import annotations

import copy
import json
import unittest
from unittest import mock

from jarvis import (agent, brain, brief, browser, catalog, cloud_brain, commands_page, control,
                    history, livestate, media, quicklane, sites, titlemask, tools, typer,
                    whichbrowser as wb, wincontrol as wc)
from jarvis.config import DEFAULTS
from tests import test_wincontrol as fakes

PF = r"C:\Program Files"
BRAVE = PF + r"\BraveSoftware\Brave-Browser\Application\brave.exe"
CHROME = PF + r"\Google\Chrome\Application\chrome.exe"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
VIVALDI = PF + r"\Vivaldi\Application\vivaldi.exe"
OPERA = PF + r"\Opera\opera.exe"
OPERA_START = PF + r"\Opera\launcher.exe"
FIREFOX = PF + r"\Mozilla Firefox\firefox.exe"
PATHS = {"chrome": CHROME, "edge": EDGE, "vivaldi": VIVALDI, "opera": OPERA}


class PC:
    """A made-up Windows: the programs on it and the one that opens web pages."""

    def __init__(self, *files, default=""):
        self.files, self._default, self.asked = set(files), default, 0

    def is_file(self, path):
        return path in self.files

    def default(self):
        self.asked += 1
        return self._default

    def places(self, exe):
        return ["", *(f for f in sorted(self.files) if f.lower().endswith("\\" + exe))]


def config(path=BRAVE):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["general"]["browser"] = path
    return cfg


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(wb.use, None)
        wb.use(None)

    def drive(self, path):
        wb.use(wb.Browser(path, wb.kind_of(path), "test"))


class Find(Base):
    def test_the_one_in_config_wins(self):
        pc = PC(BRAVE, CHROME, default=f'"{CHROME}" --single-argument %1')
        self.assertEqual(wb.find(BRAVE, pc).path, BRAVE)
        self.assertEqual(pc.asked, 0)

    def test_windows_default_when_it_is_chromium(self):
        for path in (CHROME, EDGE, VIVALDI, BRAVE):
            got = wb.find(r"C:\Apps\gone.exe", PC(CHROME, EDGE, VIVALDI, BRAVE,
                                                  default=f'"{path}" -- "%1"'))
            self.assertEqual(got.path, path)

    def test_an_installed_one_before_a_default_that_is_not_chromium(self):
        got = wb.find("", PC(EDGE, FIREFOX, default=f'"{FIREFOX}" -osint -url "%1"'))
        self.assertEqual((got.path, got.kind.exe), (EDGE, "msedge.exe"))

    def test_only_firefox_still_opens_pages(self):
        got = wb.find(BRAVE, PC(FIREFOX, default=f'"{FIREFOX}" -osint -url "%1"'))
        self.assertEqual((got.path, got.kind.name), (FIREFOX, "Firefox"))

    def test_nothing_found(self):
        for configured in ("", None, BRAVE):
            got = wb.find(configured, PC(default="nonsense"))
            self.assertEqual((got.path, got.kind.exe), (configured or "", "brave.exe"))

    def test_operas_starter_is_opera(self):
        got = wb.find("", PC(OPERA_START, default=f'"{OPERA_START}" -noautoupdate -- "%1"'))
        self.assertEqual((got.path, got.kind.exe), (OPERA_START, "opera.exe"))

    def test_a_command_without_quotes(self):
        self.assertEqual(wb.find("", PC(CHROME, default=CHROME + " %1")).path, CHROME)

    def test_the_same_browsers_as_the_installer(self):
        from suite.world import CHROMIUM_EXES
        self.assertEqual(set(wb.BY_EXE), set(CHROMIUM_EXES))
        self.assertEqual(set(wb.PLACES), set(CHROMIUM_EXES))

    def test_setup_tells_the_rest(self):
        cfg = config()
        wb.setup(cfg, PC(CHROME, default=f'"{CHROME}" %1'))
        self.assertEqual(cfg["general"]["browser"], CHROME)
        self.assertEqual((wb.exe(), wb.name()), ("chrome.exe", "Chrome"))
        self.assertIn("Chrome", cfg["stt"]["cloud_app_terms"])
        self.assertNotIn("Brave", cfg["stt"]["cloud_app_terms"])
        self.assertIn("Brave", DEFAULTS["stt"]["cloud_app_terms"])

    def test_a_look_up_that_fails_never_stops_jarvis(self):
        class Broken(PC):
            def default(self):
                raise OSError("no")
        cfg = config()
        with self.assertLogs("jarvis", "ERROR"):
            wb.setup(cfg, Broken())
        self.assertEqual((cfg, wb.exe()), (config(), "brave.exe"))


def model_texts():
    return (brain.system_prompt(config()), brain._tool_list(), cloud_brain.claude_tools(),
            agent._switch_spec())


def person_texts():
    return (catalog.buckets(), catalog.entries(), commands_page.starters(),
            commands_page.cool_ones())


class Owner(Base):
    """Brave named in config.toml: everything as it was."""

    def test_nothing_changes(self):
        sets = (brain.GENERIC, brain._NOT_TITLE, tools._VIDEO_WORDS, browser.FILLER,
                agent.BROWSERS, wc.BROWSER_EXES, history.BROWSER_EXES, typer._NOT_GAMES)
        before = [set(s) for s in sets], model_texts(), person_texts()
        cfg, pc = config(), PC(BRAVE, CHROME, default=f'"{CHROME}" %1')
        wb.setup(cfg, pc)
        self.assertEqual(cfg, config())
        self.assertEqual(([set(s) for s in sets], model_texts(), person_texts()), before)
        self.assertEqual((wb.exe(), wb.name(), wb.is_brave()), ("brave.exe", "Brave", True))

    def test_words_and_titles_stay(self):
        wb.setup(config(), PC(BRAVE))
        for s in ("Brave isn't open.", "Close Brave with all 5 tabs?", "x - Google Chrome",
                  "Brave New World - Brave", ""):
            for f in (wb.text, wb.named, wb.bare, wb.spoken, wb.key):
                self.assertEqual(f(s), s)
        self.assertFalse(wb.is_it("chrome") or wb.is_it("browser") or wb.is_it("brave"))
        self.assertEqual(wb.bars(), ("Address and search bar",))
        self.assertEqual(control.app_exes("youtube"), ("brave.exe",))
        self.assertEqual(control.app_name("brave"), "Brave")
        self.assertEqual(control.friendly("chrome.exe"), control.FRIENDLY.get("chrome.exe", "chrome"))

    def test_a_brave_window_is_closed_with_the_same_question(self):
        w = fakes.brave_world()
        q = wc._ask_close((100, 7, "brave.exe", "x - Brave"), w).question
        self.assertEqual(q, "Close Brave with all 4 tabs?")


class Texts(Base):
    def test_for_a_person(self):
        self.drive(CHROME)
        for old, new in {
                "Brave isn't open.": "The browser isn't open.",
                "I couldn't read Brave's tabs.": "I couldn't read the browser's tabs.",
                "That Brave window is gone, so nothing was closed.":
                    "That browser window is gone, so nothing was closed.",
                "Close the Brave window, with all its tabs?":
                    "Close the browser window, with all its tabs?",
                "Close Brave with all 5 tabs?": "Close the browser with all 5 tabs?",
                "Opens it in Brave, or switches.": "Opens it in the browser, or switches.",
                "move Brave to my second monitor": "move the browser to my second monitor",
                "Any open Brave tab": "Any open browser tab",
                "in a new Brave tab": "in a new browser tab",
                "Brave Search": "Brave Search"}.items():
            self.assertEqual(wb.text(old), new)

    def test_no_brave_left_for_a_friend(self):
        for path in PATHS.values():
            self.drive(path)
            for texts in (model_texts(), person_texts()):
                self.assertNotIn("Brave", json.dumps(texts, default=str).replace("Brave Search", ""))

    def test_the_model_reads_the_real_name_and_the_same_key(self):
        self.drive(EDGE)
        self.assertIn("open in Edge", brain.system_prompt(config()))
        spec = next(s for s in cloud_brain.claude_tools() if s["name"] == "app_control")
        self.assertIn("brave", spec["input_schema"]["properties"]["app"]["enum"])

    def test_a_page_title_is_never_rewritten(self):
        self.drive(CHROME)
        with mock.patch.object(wc, "_labels_showing", lambda: False):
            w = fakes.FakeWorld([fakes.entry(fakes.FakeWin(100, "Brave New World - Google Chrome"),
                                             "Brave New World", showing=True)], fg=100)
            w.add_app(100, 7, "chrome.exe", "Brave New World - Google Chrome")
            q = wc._close_tab("Brave New World", w).question
        self.assertEqual(q, 'Close the "Brave New World" tab in the browser?')


class Windows(Base):
    TITLES = {
        CHROME: ("Lofi - YouTube - Google Chrome", "Lofi - YouTube - Google Chrome (Incognito)"),
        EDGE: ("Lofi - YouTube - Microsoft\u200b Edge", "Lofi - YouTube - Personal - Microsoft\u200b Edge",
               "Lofi - YouTube and 3 more pages - Personal - Microsoft\u200b Edge"),
        VIVALDI: ("Lofi - YouTube - Vivaldi",),
        OPERA: ("Lofi - YouTube - Opera",)}

    def test_titles(self):
        for path, titles in self.TITLES.items():
            self.drive(path)
            for t in titles:
                self.assertEqual(wb.bare(t), "Lofi - YouTube", t)
                self.assertEqual(sites.of_title(t), "youtube", t)
        self.assertEqual(wb.bare("A night at the Opera"), "A night at the Opera")

    def test_the_line_about_the_window_in_front(self):
        self.drive(CHROME)
        with mock.patch.object(control, "user32"), \
                mock.patch.object(control, "_exe", lambda h: "chrome.exe"), \
                mock.patch.object(control, "_title", lambda h: "Lofi - YouTube - Google Chrome"):
            self.assertEqual(control.in_front(), "In front: Chrome (YouTube), Lofi.")
            self.assertEqual(control._brave_tab(1), "Lofi - YouTube - Google Chrome")

    def test_look_ups_use_its_program(self):
        for name, path in PATHS.items():
            self.drive(path)
            asked = []
            with mock.patch.object(browser, "app_windows", lambda e: asked.append(e) or []):
                self.assertEqual(browser.brave_tabs(), [])
                self.assertIsNone(browser.tab_named("x"))
            self.assertEqual(set(asked), {wb.exe()})
            self.assertEqual(control.app_exes("netflix"), (wb.exe(),))
            for s in (agent.BROWSERS, wc.BROWSER_EXES, history.BROWSER_EXES, livestate.BROWSER_EXES,
                      typer._NOT_GAMES, tools.volume_app("youtube")[0], tools.volume_app(name)[0]):
                self.assertIn(wb.exe(), s)

    def test_find_window_by_any_name_for_it(self):
        from jarvis import winfocus
        self.drive(CHROME)
        wins = [(5, "spotify.exe", "Spotify"), (6, "chrome.exe", "News - Google Chrome")]
        with mock.patch.object(winfocus, "top_windows", lambda: [(h, 1, t) for h, _, t in wins]), \
                mock.patch.object(control, "user32"), \
                mock.patch.object(control, "_exe", lambda h: {a: b for a, b, _ in wins}[h]):
            for said in ("brave", "browser", "youtube", "chrome", "Google Chrome"):
                self.assertEqual(control.find_window(said), 6, said)
            self.assertEqual(control.find_window("spotify"), 5)

    def test_the_start_menu(self):
        t = tools.Tools.__new__(tools.Tools)
        t._apps = [{"Name": "Google Chrome", "AppID": "Chrome"}, {"Name": "Notepad", "AppID": "n"}]
        self.drive(CHROME)
        for said in ("chrome", "browser", "brave", "Google Chrome"):
            self.assertEqual(t.find_app(said)["Name"], "Google Chrome", said)
        self.assertEqual(tools._app_exe(t._apps[0]), "chrome.exe")
        t._apps.append({"Name": "Brave", "AppID": "b"})
        self.assertEqual(t.find_app("brave")["Name"], "Brave")       # both on this PC: the named one

    def test_media(self):
        for path, app, name in ((VIVALDI, "Vivaldi.5TZYQ", "Vivaldi"), (EDGE, "MSEdge", "Edge"),
                                (CHROME, "Chrome.UserData.Profile1", "Chrome")):
            self.drive(path)
            s = media.Session(app, "Playing", "Lofi", "")
            self.assertTrue(s.browser)
            self.assertIn(f"in {name}", s.label())

    def test_mail_titles_stay_hidden_in_a_browser_we_do_not_know(self):
        self.drive(r"C:\Apps\Arc\arc.exe")
        self.assertTrue(titlemask._message("Inbox (3) - me", "arc.exe", ""))

    def test_the_page_opens_in_it(self):
        self.drive(CHROME)
        with mock.patch.object(browser.subprocess, "Popen") as popen, \
                mock.patch.object(browser.Path, "exists", lambda p: True), \
                mock.patch.object(browser, "front_brave"):
            browser.open_page(wb.path(), "https://example.com")
        popen.assert_called_once_with([CHROME, "https://example.com"])


class Phrases(Base):
    def test_its_own_name_works_in_the_fast_lanes(self):
        wc.enable()
        self.addCleanup(wc.disable)
        for name, path in PATHS.items():
            self.drive(path)
            self.assertEqual(quicklane._app(name), wb.name())
            self.assertEqual(quicklane._app("browser"), wb.name())
            for said in ("close this tab in {}", "close all {} tabs"):
                got = wc.match(said.format(name))
                self.assertIsNotNone(got, said)
                self.assertEqual(got, wc.match(said.format("brave")))
            w = fakes.FakeWorld()
            w.add_app(9, 7, wb.exe(), "News")
            self.assertEqual([x[0] for x in wc.find_apps(name, w)], [9])
            self.assertEqual(wb.key(name), "brave")
        self.assertEqual(wb.key("spotify"), "spotify")

    def test_music_words_stay_names(self):
        self.drive(OPERA)
        self.assertNotIn("opera", brain.GENERIC)
        self.drive(CHROME)
        self.assertIn("chrome", brain.GENERIC)
        wb.use(None)
        self.assertNotIn("chrome", brain.GENERIC)

    def test_app_control_takes_its_name(self):
        self.drive(CHROME)
        got = tools.validate("app_control", {"app": "chrome", "action": "next_tab"})
        self.assertEqual(got["app"], "brave")


class Safety(Base):
    def test_a_whole_window_is_always_asked_for(self):
        """app._may_close: this question is never answered by the command itself."""
        from jarvis.app import Jarvis
        for path in (BRAVE, *PATHS.values()):
            self.drive(path)
            w = fakes.brave_world()
            w.exes[7] = wb.exe()
            confirm = wc._ask_close((100, 7, wb.exe(), "x"), w)
            self.assertIn("with all 4 tabs", confirm.question)
            app = mock.Mock(spec=["_in_call", "listener"])
            app._in_call.return_value = False
            self.assertFalse(Jarvis._may_close(app, "close the browser", confirm, {}))

    def test_the_browser_with_the_call_is_never_closed(self):
        for path in PATHS.values():
            self.drive(path)
            app = wb.exe().removesuffix(".exe")
            for q in ("Close Brave with all 4 tabs?", "Close the Brave window, with all its tabs?",
                      'Close the "Meet" tab in Brave?'):
                self.assertTrue(wc.ends_call(app, wb.text(q)), (app, q))
            self.assertFalse(wc.ends_call(app, "Close Notepad?"))

    def test_the_address_bar_is_never_typed_into(self):
        for path in PATHS.values():
            self.drive(path)
            for bar in wb.bars():
                self.assertTrue(typer.is_address_bar({"name": bar}, wb.exe()))


if __name__ == "__main__":
    unittest.main()
