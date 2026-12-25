"""Opening apps: what the box says, and apps the Start menu doesn't list (games). Made-up
shortcuts and manifests in a temp folder; nothing is started (os.startfile is a mock)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import control_pc, tools


class SaidHowTest(unittest.TestCase):
    def test_only_a_real_tab_switch_is_said(self):
        for url in ("https://www.youtube.com/watch?v=abc", "youtu.be/abc"):
            self.assertEqual(tools.Tools._said_how("switched", url), tools.SWITCHED_NOTE, url)
        for url in ("", "https://claude.ai/new", "https://www.youtube.com/", "https://www.youtube.com/@channel"):
            self.assertEqual(tools.Tools._said_how("switched", url), tools.SWITCHED_PAGE, url)
        for how in ("opened", "reused", None):
            self.assertIsNone(tools.Tools._said_how(how, "https://www.youtube.com/watch?v=abc"))


def app(name):
    return {"Name": name, "AppID": name}


class PickTest(unittest.TestCase):
    APPS = [app(n) for n in (
        "Grand Theft Auto VI", "Counter-Strike 2", "Mortal Kombat 1", "Fortnite",
        "Cyberpunk 2077", "EA SPORTS FC\u2122 26", "The Witcher III", "Resident Evil 4",
        "Resident Evil VII", "Notepad")]

    def one(self, said):
        hit, near = tools.pick_app(said, self.APPS)
        return hit["Name"] if hit else near

    def test_clearly_meant(self):
        for said, name in (("GTA 6", "Grand Theft Auto VI"), ("G T A six", "Grand Theft Auto VI"),
                           ("the GTA 6 app", "Grand Theft Auto VI"),
                           ("Grand Theft Auto 6", "Grand Theft Auto VI"),
                           ("GTA", "Grand Theft Auto VI"), ("CS 2", "Counter-Strike 2"),
                           ("MK1", "Mortal Kombat 1"), ("FC 26", "EA SPORTS FC\u2122 26"),
                           ("witcher 3", "The Witcher III"), ("Resident Evil 7", "Resident Evil VII"),
                           ("cyber punk", "Cyberpunk 2077"), ("cyber pank 2077", "Cyberpunk 2077")):
            self.assertEqual(self.one(said), name, said)

    def test_weak_or_two_alike_is_never_opened(self):
        for said in ("GTA 5", "Mortal Kombat 11", "Resident Evil", "sports", "Jukebox", "it"):
            self.assertIsNone(tools.pick_app(said, self.APPS)[0], said)
        self.assertEqual(self.one("Resident Evil"), ["Resident Evil 4", "Resident Evil VII"])
        self.assertIn("Grand Theft Auto VI", self.one("GTA 5"))
        self.assertEqual(self.one("fort night")[0], "Fortnite")      # close, not clear: named


class InstalledTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        desk = self.root / "Desktop"
        steam = self.root / "Steam" / "steamapps"
        epic = self.root / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        for d in (desk / "G", steam, epic):
            d.mkdir(parents=True)
        for f in (desk / "Grand Theft Auto VI.lnk", desk / "G" / "Cities2.exe - Shortcut.lnk",
                  desk / "Uninstall Thing.lnk", desk / "notes.txt"):
            f.write_text("x")
        (steam / "appmanifest_730.acf").write_text(
            '"AppState" { "appid" "730" "name" "Counter-Strike 2" }')
        (epic / "a.item").write_text(json.dumps(
            {"DisplayName": "Fortnite", "CatalogNamespace": "fn", "CatalogItemId": "id",
             "AppName": "Fortnite"}))
        (epic / "broken.item").write_text("{")
        (desk / "Wallpaper.url").write_text("[InternetShortcut]\nURL=steam://rungameid/431960")
        for p in (mock.patch.object(tools, "_desktop_dirs", lambda: [str(desk)]),
                  mock.patch.object(tools, "_shortcut_target", lambda f: "D:\\Games\\game.exe"),
                  mock.patch.object(tools.games, "steam_roots", lambda: [str(steam.parent)]),
                  mock.patch.dict(os.environ, {"PROGRAMDATA": str(self.root)})):
            p.start()
            self.addCleanup(p.stop)
        self.t = tools.Tools.__new__(tools.Tools)
        self.t._apps = [app("Notepad"), app("Paint")]

    def test_read_from_files(self):
        got = {a["Name"]: a["AppID"] for a in tools.installed_apps()}
        self.assertEqual(sorted(got), ["Cities2", "Counter-Strike 2", "Fortnite",
                                       "Grand Theft Auto VI", "Wallpaper"])
        self.assertEqual(got["Counter-Strike 2"], "steam://rungameid/730")
        self.assertEqual(got["Fortnite"], "com.epicgames.launcher://apps/fn%3Aid%3AFortnite"
                                          "?action=launch&silent=true")

    def test_only_programs_and_game_links(self):
        desk = self.root / "Desktop"
        for name in ("Salary Slip March.lnk", "CyberGhost.lnk", "Game Setup.lnk"):
            (desk / name).write_text("x")
        (desk / "Bank.url").write_text("[InternetShortcut]\nURL=https://example.com")
        targets = {"Salary Slip March.lnk": "C:\\Apps\\slip.pdf",
                   "CyberGhost.lnk": "C:\\Apps\\CyberGhostSetup.exe"}
        with mock.patch.object(tools, "_shortcut_target",
                               lambda f: targets.get(Path(f).name, "D:\\Games\\game.exe")):
            names = {a["Name"] for a in tools.installed_apps()}
        self.assertFalse(names & {"Salary Slip March", "CyberGhost", "Game Setup", "Bank"}, names)
        self.assertIn("Grand Theft Auto VI", names)

    def test_new_window_of_a_game_link_in_control_mode(self):
        with mock.patch.object(control_pc.os, "startfile", create=True) as start, \
                mock.patch("jarvis.timing.effect"), mock.patch("subprocess.Popen") as popen:
            control_pc.PC._start("steam://rungameid/730", True)
        start.assert_called_once_with("steam://rungameid/730")
        popen.assert_not_called()

    def test_looked_up_only_without_a_start_menu_match_and_kept(self):
        with mock.patch.object(tools, "installed_apps", wraps=tools.installed_apps) as read:
            self.assertEqual(self.t.find_app("notepad")["Name"], "Notepad")
            read.assert_not_called()
            self.assertEqual(self.t.find_app("GTA 6")["Name"], "Grand Theft Auto VI")
            self.assertEqual(self.t.find_app("CS 2")["Name"], "Counter-Strike 2")
            read.assert_called_once()

    def test_opens_the_shortcut_or_link_as_it_is(self):
        with mock.patch.object(tools.os, "startfile", create=True) as start, \
                mock.patch.object(tools.timing, "effect"):
            for said in ("GTA 6", "Fortnite"):
                hit = self.t.find_app(said)
                tools.Tools._launch_app(hit)
                start.assert_called_with(hit["AppID"])

    def test_not_found_names_the_nearest(self):
        self.assertIsNone(self.t.find_app("GTA 5"))
        said = self.t._no_app("GTA 5")
        self.assertTrue(said.startswith("I couldn't find an app called GTA 5. The nearest"), said)
        self.assertIn("Grand Theft Auto VI", said)
        self.assertEqual(self.t._no_app("qqqqzzzz"), "I couldn't find an app called qqqqzzzz.")


if __name__ == "__main__":
    unittest.main()
