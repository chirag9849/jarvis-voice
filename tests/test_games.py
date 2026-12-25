"""The game detector (design note: while he plays a GPU-heavy game, Jarvis's
local models stay off the graphics card; "it has to be a hard rule").

Fakes only: made-up process lists, paths, foreground app, Windows' notification state,
GPU numbers and a fake clock. No real process, window, registry or GPU call; the only
real files are in a temp folder (Steam library parsing)."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import games
from jarvis.config import DEFAULTS

WAIT = 5.0


def wait_for(cond, timeout=WAIT):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.002)
    return cond()


def parts(p):
    return tuple(x.lower() for x in games._parts(p))


def fake_libraries():
    return games.Libraries(
        roots={parts(r"D:\Steam\steamapps\common"): {"fc 26": "EA SPORTS FC 26"},
               parts(r"C:\SteamLibrary\steamapps\common"): {}},
        game_dirs={parts(r"D:\Games\Fortnite"): "Fortnite"},
        app_roots=[parts(r"D:\Steam")])


class FakeSources:
    """The world, made up: processes [(pid, name, path)], the app in front, Windows'
    notification state, the GPU's 3D use per pid, files next to an .exe."""

    def __init__(self):
        self.procs = []
        self.fg = None
        self.quns = 5                 # QUNS_ACCEPTS_NOTIFICATIONS: nothing full screen
        self.gpu = None
        self.files = set()
        self.libs = fake_libraries()
        self.fail = False
        self.list_calls = 0
        self.path_calls = []
        self.closed = 0

    def add(self, pid, name, path=None):
        self.procs.append((pid, name, path))

    def remove(self, pid):
        self.procs = [p for p in self.procs if p[0] != pid]

    def list_procs(self):
        self.list_calls += 1
        if self.fail:
            raise RuntimeError("process list failed")
        return [(pid, name) for pid, name, _ in self.procs]

    def path_of(self, pid):
        self.path_calls.append(pid)
        for p, _, path in self.procs:
            if p == pid:
                return path
        return None

    def foreground_pid(self):
        return self.fg

    def notification_state(self):
        return self.quns

    def gpu_3d(self):
        return self.gpu

    def close(self):
        self.closed += 1

    def has_file(self, folder, name):
        return (folder.lower(), name) in self.files

    def libraries(self, extra=()):
        return self.libs


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def make(**settings):
    src, clock, events = FakeSources(), Clock(), []
    s = games.Settings.from_config({"games": settings})
    d = games.Detector(sources=src, settings=s, clock=clock, notify=events.append)
    return d, src, clock, events


class ClassifyTest(unittest.TestCase):
    """Rules 1 and 2: what a process is, from its name and where its .exe lives."""

    def setUp(self):
        self.d, self.src, _, _ = make()

    def game(self, name, path=None):
        res = self.d.classify(name, path)
        return res and res[1]

    def test_known_games_by_name_any_case(self):
        self.assertEqual(self.game("cs2.exe"), "Counter-Strike 2")
        self.assertEqual(self.game("CS2.EXE"), "Counter-Strike 2")
        self.assertEqual(self.game("FortniteClient-Win64-Shipping.exe"), "Fortnite")
        self.assertEqual(self.game("FC26.exe"), "EA SPORTS FC 26")
        self.assertEqual(self.game("FIFA21.exe"), "FIFA 21")
        self.assertEqual(self.game("VALORANT-Win64-Shipping.exe"), "VALORANT")
        self.assertEqual(self.game("r5apex.exe"), "Apex Legends")
        self.assertEqual(self.game("TslGame.exe"), "PUBG")
        self.assertEqual(self.game("cs2.exe", r"D:\anywhere\cs2.exe"), "Counter-Strike 2")

    def test_extra_and_never_from_settings(self):
        d, _, _, _ = make(extra=["MyShooter.exe", "racer"], never=["cs2.exe"])
        self.assertEqual(d.classify("myshooter.exe", None)[1], "MyShooter")
        self.assertEqual(d.classify("Racer.exe", None)[1], "racer")
        self.assertIsNone(d.classify("cs2.exe", r"C:\SteamLibrary\steamapps\common\CS\cs2.exe"))

    def test_app_passes_the_whole_config(self):
        """2026-12-14: app.py passed cfg["games"], but configure() reads cfg["games"] itself,
        so `[games] extra` in config.toml was ignored (rekordbox never counted)."""
        cfg = {"games": dict(DEFAULTS["games"], extra=["rekordbox.exe"])}
        self.assertIn("rekordbox.exe", games.Settings.from_config(cfg).known)
        app = Path(games.__file__).with_name("app.py").read_text(encoding="utf-8")
        self.assertTrue("games.configure(self.cfg)" in app)

    def test_steam_library_uses_the_manifest_name(self):
        self.assertEqual(self.game("FC26_Trial.exe",
                                   r"D:\Steam\steamapps\common\FC 26\FC26_Trial.exe"),
                         "EA SPORTS FC 26")
        self.assertEqual(self.game("Crab Game.exe",
                                   r"C:\SteamLibrary\steamapps\common\Crab Game\Crab Game.exe"),
                         "Crab Game")
        self.assertEqual(self.game("game.exe", r"C:\SteamLibrary\steamapps\common\Deep One\bin"
                                               r"\x64\game.exe"), "Deep One")

    def test_any_games_folder_counts(self):
        # a Steam library the vdf doesn't list, a D:\Games, Epic, Xbox, Riot
        self.assertEqual(self.game("x.exe", r"F:\Lib\steamapps\common\Some Game\x.exe"),
                         "Some Game")
        self.assertEqual(self.game("Cities2.exe", r"D:\Games\City-Builder-2-Repack"
                                                  r"\Cities Skylines II\Cities2.exe"),
                         "Cities: Skylines II")             # the known name wins
        self.assertEqual(self.game("Other2.exe", r"D:\Games\City-Builder-2-Repack"
                                                 r"\Cities Skylines II\Other2.exe"),
                         "City Builder 2")
        self.assertEqual(self.game("FortniteThing.exe", r"D:\Games\Fortnite\FortniteGame\Binaries"
                                                        r"\Win64\FortniteThing.exe"), "Fortnite")
        self.assertEqual(self.game("halo.exe", r"C:\XboxGames\Halo Infinite\Content\halo.exe"),
                         "Halo Infinite")
        self.assertEqual(self.game("VALORANT.exe", r"D:\Games\Riot Games\VALORANT\live"
                                                   r"\VALORANT.exe"), "VALORANT")
        self.assertEqual(self.game("ac.exe", r"C:\Program Files (x86)\Ubisoft\Ubisoft Game "
                                             r"Launcher\games\Assassin's Creed\ac.exe"),
                         "Assassin's Creed")
        self.assertEqual(self.game("pvz.exe", r"D:\Games\GardenWars\Game Files\pvz.exe"), "GardenWars")

    def test_wallpaper_engine_is_never_a_game(self):
        base = r"D:\Steam\steamapps\common\wallpaper_engine"
        for exe in (r"wallpaper64.exe", r"wallpaper32.exe", r"bin\webwallpaper64.exe",
                    r"bin\wallpaperservice64.exe", r"bin\wallpaperui.exe", r"launcher.exe",
                    r"projects\defaultprojects\sheep\sheep.exe"):
            name = exe.split("\\")[-1]
            self.assertIsNone(self.d.classify(name, base + "\\" + exe), exe)
        self.src.files.add((base.lower(), "steam_api64.dll"))     # its own engine files
        self.assertIsNone(self.d.classify("wallpaper64.exe", base + r"\wallpaper64.exe"))

    def test_never_list_wins_even_in_a_games_folder(self):
        for name in ("brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "vlc.exe",
                     "mpc-hc64.exe", "dwm.exe", "obs64.exe", "Discord.exe", "Spotify.exe",
                     "claude.exe", "pythonw.exe", "llama-server.exe", "whisper-server.exe",
                     "NVIDIA Overlay.exe", "RadeonSoftware.exe"):
            self.assertIsNone(self.d.classify(name, r"D:\Games\Stuff\\" + name), name)
            self.assertIsNone(self.d.classify(name, None), name)

    def test_launchers_and_their_helpers_are_not_games(self):
        cases = [
            ("steam.exe", r"D:\Steam\steam.exe"),
            ("steamwebhelper.exe", r"D:\Steam\bin\cef\cef.win64\steamwebhelper.exe"),
            ("streaming_client.exe", r"D:\Steam\streaming_client.exe"),
            ("x64launcher.exe", r"D:\Steam\bin\x64launcher.exe"),
            ("WriteMiniDump.exe", r"D:\Steam\WriteMiniDump.exe"),
            ("EpicGamesLauncher.exe", r"C:\Program Files\Epic Games\Launcher\Portal\Binaries"
                                      r"\Win64\EpicGamesLauncher.exe"),
            ("EpicOnlineServicesHost.exe", r"C:\Program Files (x86)\Epic Games\Epic Online "
                                           r"Services\service\EpicOnlineServicesHost.exe"),
            ("EADesktop.exe", r"C:\Program Files\Electronic Arts\EA Desktop\EADesktop.exe"),
            ("RiotClientServices.exe", r"D:\Games\Riot Games\Riot Client\RiotClientServices.exe"),
            ("Riot Client.exe", r"D:\Games\Riot Games\Riot Client\RiotClientElectron\Riot "
                                r"Client.exe"),
            ("FortniteLauncher.exe", r"D:\Games\Fortnite\FortniteGame\Binaries\Win64"
                                     r"\FortniteLauncher.exe"),
            ("CrashReportClient.exe", r"D:\Games\Fortnite\Engine\Binaries\Win64"
                                      r"\CrashReportClient.exe"),
            ("UnityCrashHandler64.exe", r"D:\Games\Space Farm\UnityCrashHandler64.exe"),
            ("vc_redist.x64.exe", r"D:\Steam\steamapps\common\Steamworks Shared"
                                  r"\_CommonRedist\vcredist\2022\vc_redist.x64.exe"),
            ("Touchup.exe", r"D:\Steam\steamapps\common\FC 26\__Installer\Touchup.exe"),
            ("EAAntiCheat.GameServiceLauncher.exe", r"D:\Steam\steamapps\common\FC 26"
                                                    r"\EAAntiCheat.GameServiceLauncher.exe"),
            ("REDprelauncher.exe", r"D:\Steam\steamapps\common\Cyberpunk 2077"
                                   r"\REDprelauncher.exe"),
            ("unins000.exe", r"D:\Games\Lab Escape\unins000.exe"),
            ("UninstallHelper-Win64-Shipping.exe", None),
            ("EOSOverlayRenderer-Win64-Shipping.exe", None),
        ]
        for name, path in cases:
            self.assertIsNone(self.d.classify(name, path), name)

    def test_game_engine_files_and_unreal_builds_count_anywhere(self):
        folder = r"F:\Stuff\Spider Game\bin"
        path = folder + r"\Spidey.exe"
        self.assertIsNone(self.d.classify("Spidey.exe", path))       # no engine files yet
        self.d._dirs.clear()
        self.src.files.add((folder.lower(), "UnityPlayer.dll".lower()))
        self.assertEqual(self.d.classify("Spidey.exe", path)[1], "Spider Game")
        self.assertEqual(self.d.classify("Proto-Win64-Shipping.exe", r"D:\x\Proto-Win64-Shipping"
                                                                     r".exe")[1], "Proto")
        self.assertEqual(self.d.classify("Proto-Win64-Shipping.exe", None)[1], "Proto")

    def test_windows_own_programs_never_count(self):
        sysdir = os.environ.get("SystemRoot", r"C:\Windows") + r"\System32"
        self.src.files.add((sysdir.lower(), "steam_api64.dll"))
        self.assertIsNone(self.d.classify("odd.exe", sysdir + r"\odd.exe"))

    def test_ordinary_programs_dont_count(self):
        self.assertIsNone(self.d.classify("Code.exe", r"C:\Program Files\VS Code\Code.exe"))
        self.assertIsNone(self.d.classify("odd.exe", None))

    def test_pretty_names(self):
        self.assertEqual(games._pretty("Road-Racer-2-Repack"), "Road Racer 2")
        self.assertEqual(games._pretty("Marvel's Spider-Man 2 [FitGirl Repack]"),
                         "Marvel's Spider-Man 2")
        self.assertEqual(games._pretty("EA SPORTS FC\u2122 26"), "EA SPORTS FC 26")
        self.assertEqual(games._pretty_stem("SHProto-Win64-Shipping.exe"), "SHProto")


class CheckTest(unittest.TestCase):
    """Whole checks: several processes, rules 3 and 4, the hold, on_change."""

    def test_nothing_running(self):
        d, src, clock, events = make()
        src.add(1, "explorer.exe", r"C:\Windows\explorer.exe")
        src.add(2, "brave.exe", r"C:\Program Files\BraveSoftware\brave.exe")
        src.add(3, "wallpaper64.exe", r"D:\Steam\steamapps\common\wallpaper_engine"
                                      r"\wallpaper64.exe")
        src.add(4, "steam.exe", r"D:\Steam\steam.exe")
        d.tick()
        self.assertIsNone(d.game)
        self.assertEqual(events, [])

    def test_known_game_found_and_ends_after_the_hold(self):
        d, src, clock, events = make()
        src.add(10, "cs2.exe", r"C:\SteamLibrary\steamapps\common\Counter-Strike Global "
                               r"Offensive\game\bin\win64\cs2.exe")
        with self.assertLogs("jarvis", level="INFO") as logs:
            d.tick()
        self.assertEqual(d.game, "Counter-Strike 2")
        self.assertIn("games: Counter-Strike 2 running", logs.output[0])
        self.assertIn("local GPU models off", logs.output[0])
        src.remove(10)
        clock.t += 2
        d.tick()                                          # gone 2 s: still counts
        self.assertEqual(d.game, "Counter-Strike 2")
        clock.t += 7.9                                    # 9.9 s after last seen
        d.tick()
        self.assertEqual(d.game, "Counter-Strike 2")
        clock.t += 0.1                                    # 10 s
        with self.assertLogs("jarvis", level="INFO") as logs:
            d.tick()
        self.assertIsNone(d.game)
        self.assertIn("games: Counter-Strike 2 ended", logs.output[0])
        self.assertEqual(events, ["Counter-Strike 2", None])

    def test_alt_tab_or_a_loading_gap_doesnt_flap(self):
        d, src, clock, events = make()
        src.add(10, "FC26.exe", r"D:\Steam\steamapps\common\FC 26\FC26.exe")
        for t in range(0, 60, 2):
            clock.t = 1000 + t
            if t in (10, 12, 14, 30):                     # briefly not seen
                src.procs = []
            else:
                src.procs = [(10, "FC26.exe", r"D:\Steam\steamapps\common\FC 26"
                                              r"\FC26.exe")]
            d.tick()
        self.assertEqual(events, ["EA SPORTS FC 26"])     # once, no flapping

    def test_one_change_per_event_and_switching_games(self):
        d, src, clock, events = make()
        src.add(10, "cs2.exe")
        d.tick()
        d.tick()
        src.add(11, "FortniteClient-Win64-Shipping.exe")
        d.tick()                                          # both: keep the one showing
        self.assertEqual(d.game, "Counter-Strike 2")
        src.remove(10)
        clock.t += 1
        d.tick()
        self.assertEqual(d.game, "Fortnite")
        src.remove(11)
        clock.t += 10
        d.tick()
        self.assertEqual(events, ["Counter-Strike 2", "Fortnite", None])

    def test_full_screen_direct3d_counts_until_the_app_exits(self):
        d, src, clock, events = make()
        src.add(20, "SomeIndie.exe", r"D:\Odd Place\SomeIndie.exe")
        src.fg, src.quns = 20, games.QUNS_RUNNING_D3D_FULL_SCREEN
        d.tick()
        self.assertEqual(d.game, "SomeIndie")
        self.assertIn("full-screen Direct3D", d.why)
        src.fg, src.quns = 99, 5                          # alt-tab: not full screen any more
        clock.t += 60
        d.tick()
        self.assertEqual(d.game, "SomeIndie")             # still running = still a game
        src.remove(20)
        clock.t += 1
        d.tick()
        clock.t += 10
        d.tick()
        self.assertIsNone(d.game)
        self.assertEqual(events, ["SomeIndie", None])

    def test_full_screen_browser_or_player_is_not_a_game(self):
        d, src, clock, events = make()
        for pid, name in ((30, "brave.exe"), (31, "vlc.exe"), (32, "explorer.exe")):
            src.add(pid, name, rf"C:\Program Files\X\{name}")
            src.fg, src.quns = pid, games.QUNS_RUNNING_D3D_FULL_SCREEN
            d.tick()
            self.assertIsNone(d.game, name)

    def test_full_screen_with_no_app_in_front_still_counts(self):
        d, src, clock, events = make()
        src.fg, src.quns = None, games.QUNS_RUNNING_D3D_FULL_SCREEN
        d.tick()
        self.assertEqual(d.game, "a full-screen game")

    def test_busy_or_presentation_state_alone_is_not_a_game(self):
        d, src, clock, events = make()
        src.add(40, "POWERPNT.EXE", r"C:\Program Files\Microsoft Office\POWERPNT.EXE")
        src.fg = 40
        for q in (2, 4, 5, 7):                            # busy, presentation, normal, app
            src.quns = q
            d.tick()
            self.assertIsNone(d.game, q)

    def test_gpu_heavy_app_in_front_counts_after_three_checks(self):
        d, src, clock, events = make()
        src.add(50, "Mystery.exe", r"D:\Odd\Mystery.exe")
        src.fg = 50
        src.gpu = {50: 85.0, 7: 3.0}
        d.tick(with_gpu=True)
        d.tick(with_gpu=True)
        self.assertIsNone(d.game)                          # 2 checks: not yet
        d.tick(with_gpu=True)
        self.assertEqual(d.game, "Mystery")
        self.assertIn("85% busy", d.why)
        src.fg, src.gpu = 7, {50: 0.0}                    # alt-tab to the desktop
        clock.t += 120
        d.tick(with_gpu=True)
        self.assertEqual(d.game, "Mystery")               # until it exits
        self.assertEqual(events, ["Mystery"])

    def test_gpu_rule_needs_checks_in_a_row_and_in_front(self):
        d, src, clock, events = make()
        src.add(50, "Mystery.exe", r"D:\Odd\Mystery.exe")
        src.fg = 50
        for pct in (90, 90, 10, 90, 90):                  # a dip resets the count
            src.gpu = {50: pct}
            d.tick(with_gpu=True)
        self.assertIsNone(d.game)
        src.fg = 1                                        # heavy but not in front
        for _ in range(5):
            src.gpu = {50: 99.0}
            d.tick(with_gpu=True)
        self.assertIsNone(d.game)
        d2, src2, _, _ = make()                           # without with_gpu: no rule 4
        src2.add(50, "Mystery.exe", r"D:\Odd\Mystery.exe")
        src2.fg, src2.gpu = 50, {50: 99.0}
        for _ in range(5):
            d2.tick()
        self.assertIsNone(d2.game)

    def test_gpu_heavy_browser_or_wallpaper_never_counts(self):
        d, src, clock, events = make()
        src.add(60, "brave.exe", r"C:\Program Files\BraveSoftware\brave.exe")
        src.add(61, "wallpaper64.exe", r"D:\Steam\steamapps\common\wallpaper_engine"
                                       r"\wallpaper64.exe")
        for fg in (60, 61):
            src.fg, src.gpu = fg, {60: 95.0, 61: 95.0}
            for _ in range(5):
                d.tick(with_gpu=True)
        self.assertIsNone(d.game)

    def test_gpu_rule_can_be_turned_off(self):
        d, src, clock, events = make(gpu_check=False)
        src.add(50, "Mystery.exe", r"D:\Odd\Mystery.exe")
        src.fg, src.gpu = 50, {50: 99.0}
        for _ in range(5):
            d.tick(with_gpu=True)
        self.assertIsNone(d.game)

    def test_paths_are_read_once_per_process(self):
        d, src, clock, events = make()
        src.add(70, "a.exe", r"C:\Program Files\A\a.exe")
        src.add(71, "b.exe", r"C:\Program Files\B\b.exe")
        src.add(72, "brave.exe", r"C:\x\brave.exe")       # never list: no path needed
        src.add(73, "cs2.exe", r"C:\x\cs2.exe")           # known: no path needed
        for _ in range(5):
            d.tick()
        self.assertEqual(sorted(src.path_calls), [70, 71])
        src.procs = [(70, "c.exe", r"C:\Program Files\C\c.exe")]   # pid reused by another
        d.tick()
        self.assertEqual(sorted(src.path_calls), [70, 70, 71])

    def test_a_failed_check_keeps_the_answer_and_doesnt_raise(self):
        d, src, clock, events = make()
        src.add(10, "cs2.exe")
        d.tick()
        src.fail = True
        clock.t += 60
        with self.assertLogs("jarvis", level="WARNING"):
            d.tick()
        self.assertEqual(d.game, "Counter-Strike 2")
        self.assertEqual(d.checked_at, clock.t)           # quick() won't retry at once

    def test_notify_that_raises_doesnt_break_the_detector(self):
        src, clock = FakeSources(), Clock()

        def boom(name):
            raise RuntimeError("callback broke")

        d = games.Detector(sources=src, settings=games.Settings(), clock=clock, notify=boom)
        src.add(10, "cs2.exe")
        d.tick()
        self.assertEqual(d.game, "Counter-Strike 2")

    def test_quick_check_at_most_once_per_interval(self):
        d, src, clock, events = make(interval=2.0)
        src.add(10, "cs2.exe")
        d.quick()
        d.quick()
        self.assertEqual(src.list_calls, 1)
        clock.t += 2.0
        d.quick()
        self.assertEqual(src.list_calls, 2)

    def test_quick_check_never_waits_for_another_check(self):
        d, src, clock, events = make()
        d._checking.acquire()                             # another check is running
        try:
            t0 = time.perf_counter()
            d.quick()
            self.assertLess(time.perf_counter() - t0, 0.5)
            self.assertEqual(src.list_calls, 0)
        finally:
            d._checking.release()


class SettingsTest(unittest.TestCase):
    def test_config_defaults_have_a_games_section(self):
        self.assertIn("games", DEFAULTS)
        s = games.Settings.from_config(DEFAULTS)
        self.assertGreater(s.interval, 0)
        self.assertEqual(s.hold, 10.0)
        self.assertIn("cs2.exe", s.known)
        self.assertIn("wallpaper64.exe", s.never)

    def test_overrides(self):
        s = games.Settings.from_config({"games": {"interval": 5, "hold": 3, "gpu_level": 50,
                                                  "gpu_checks": 2, "folders": [r"D:\MyGames"]}})
        self.assertEqual((s.interval, s.hold, s.gpu_level, s.gpu_checks),
                         (5.0, 3.0, 50.0, 2))
        self.assertEqual(s.folders, (r"D:\MyGames",))
        s = games.Settings.from_config({})
        self.assertEqual(s.interval, games.DEFAULTS["interval"])

    def test_extra_folder_is_a_library(self):
        libs = games.Libraries(roots={parts(r"D:\MyGames"): {}})
        p = r"D:\MyGames\Shooter X\bin\shooter.exe"
        self.assertEqual(libs.game_at(games._parts(p), list(parts(p))), "Shooter X")


class LibraryFilesTest(unittest.TestCase):
    """Steam's own files, made up in a temp folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.steam = self.root / "Steam"
        self.lib2 = self.root / "SteamLibrary"
        (self.steam / "steamapps").mkdir(parents=True)
        (self.lib2 / "steamapps").mkdir(parents=True)
        lib2 = str(self.lib2).replace("\\", "\\\\")
        steam = str(self.steam).replace("\\", "\\\\")
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n'
            '\t\t"path"\t\t"%s"\n\t\t"apps"\n\t\t{\n\t\t\t"730"\t\t"1"\n\t\t}\n\t}\n}\n'
            % (steam, lib2), encoding="utf-8")
        (self.lib2 / "steamapps" / "appmanifest_730.acf").write_text(
            '"AppState"\n{\n\t"appid"\t\t"730"\n\t"name"\t\t"Counter-Strike 2"\n'
            '\t"installdir"\t\t"Counter-Strike Global Offensive"\n}\n', encoding="utf-8")
        (self.steam / "steamapps" / "appmanifest_2.acf").write_text(
            '"AppState"\n{\n\t"name"\t\t"EA SPORTS FC\u2122 26"\n\t"installdir"\t\t"FC 26"\n}\n',
            encoding="utf-8")

    def test_reads_every_library_and_its_names(self):
        libs = games.steam_libraries(str(self.steam))
        self.assertEqual([p.lower() for p in libs],
                         [str(self.steam).lower(), str(self.lib2).lower()])
        self.assertEqual(games.steam_names(str(self.lib2)),
                         {"counter-strike global offensive": "Counter-Strike 2"})
        self.assertEqual(games.steam_names(str(self.steam)), {"fc 26": "EA SPORTS FC 26"})

    def test_find_libraries(self):
        with mock.patch.object(games, "steam_roots", return_value=[str(self.steam)]), \
                mock.patch.object(games, "_epic_games",
                                  return_value=[(r"D:\Games\Fortnite", "Fortnite")]), \
                mock.patch.object(games, "_registry_games", return_value=[]):
            libs = games.find_libraries([r"D:\MyGames"])
        common2 = parts(str(self.lib2 / "steamapps" / "common"))
        self.assertIn(common2, libs.roots)
        self.assertEqual(libs.roots[common2], {"counter-strike global offensive":
                                               "Counter-Strike 2"})
        self.assertIn(parts(r"D:\MyGames"), libs.roots)
        self.assertEqual(libs.game_dirs[parts(r"D:\Games\Fortnite")], "Fortnite")
        self.assertIn(parts(str(self.steam)), libs.app_roots)
        p = str(self.lib2 / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game"
                / "bin" / "win64" / "vconsole2.exe")
        self.assertEqual(libs.game_at(games._parts(p), list(parts(p))), "Counter-Strike 2")

    def test_missing_files_mean_no_libraries_not_an_error(self):
        nowhere = str(self.root / "nope")
        self.assertEqual(games.steam_libraries(nowhere), [os.path.normpath(nowhere)])
        self.assertEqual(games.steam_names(nowhere), {})


class ModuleApiTest(unittest.TestCase):
    """gpu_game() / is_gaming() / start() / stop() on a fake detector."""

    def setUp(self):
        self.src, self.clock = FakeSources(), Clock()
        self.d = games.Detector(sources=self.src, settings=games.Settings(interval=0.01, hold=0.0),
                                clock=self.clock, notify=games._notify)
        old = games._detector
        games._detector = self.d
        self.addCleanup(setattr, games, "_detector", old)
        self.addCleanup(games.stop)

    def test_gpu_game_before_start_checks_once(self):
        self.d.settings.interval = 2.0
        self.src.add(10, "cs2.exe")
        self.assertEqual(games.gpu_game(), "Counter-Strike 2")
        self.assertTrue(games.is_gaming())
        self.assertEqual(self.src.list_calls, 1)
        self.src.procs = []
        self.assertEqual(games.gpu_game(), "Counter-Strike 2")   # cached within interval
        self.assertEqual(self.src.list_calls, 1)
        self.clock.t += 2.0
        self.assertIsNone(games.gpu_game())               # hold 0: ends at once
        self.assertFalse(games.is_gaming())
        self.assertEqual(self.src.list_calls, 2)

    def test_ravescreen_full_screen_is_not_playing(self):
        self.src.add(20, "RaveScreen.exe", r"D:\Apps\RaveScreen\RaveScreen.exe")
        self.src.fg, self.src.quns = 20, games.QUNS_RUNNING_D3D_FULL_SCREEN
        self.assertTrue(games.is_gaming())                 # marked as running: the card is its own
        self.assertIn("full-screen Direct3D", self.d.why)
        self.assertFalse(games.is_playing())               # but keys and typing still work

    def test_gpu_game_never_raises(self):
        self.src.fail = True
        with self.assertLogs("jarvis", level="WARNING"):
            self.assertIsNone(games.gpu_game())
        with mock.patch.object(games, "_get", side_effect=RuntimeError("broken")):
            self.assertIsNone(games.gpu_game())
            self.assertFalse(games.is_gaming())

    def test_watcher_calls_on_change_once_per_change(self):
        got = []
        self.src.add(10, "cs2.exe")
        games.start(got.append)
        self.assertTrue(wait_for(lambda: got == ["Counter-Strike 2"]))
        n = self.src.list_calls
        self.assertTrue(wait_for(lambda: self.src.list_calls >= n + 5))   # keeps checking
        self.assertEqual(got, ["Counter-Strike 2"])
        self.assertEqual(games.gpu_game(), "Counter-Strike 2")
        self.src.procs = []
        self.assertTrue(wait_for(lambda: got == ["Counter-Strike 2", None]))
        self.assertIsNone(games.gpu_game())
        games.stop()
        self.assertFalse(games._watching())
        self.assertGreaterEqual(self.src.closed, 1)

    def test_start_twice_is_one_watcher_with_two_callbacks(self):
        a, b = [], []
        games.start(a.append)
        first = games._watcher
        games.start(b.append)
        self.assertIs(games._watcher, first)
        self.src.add(10, "cs2.exe")
        self.assertTrue(wait_for(lambda: a == ["Counter-Strike 2"] and b == ["Counter-Strike 2"]))

    def test_a_callback_that_raises_doesnt_stop_others_or_the_watcher(self):
        good = []

        def bad(name):
            raise RuntimeError("callback broke")

        with self.assertLogs("jarvis", level="ERROR") as logs:
            games.start(bad)
            games.start(good.append)
            self.src.add(10, "cs2.exe")
            self.assertTrue(wait_for(lambda: good == ["Counter-Strike 2"]))
            self.src.procs = []
            self.assertTrue(wait_for(lambda: good == ["Counter-Strike 2", None]))
        self.assertTrue(any("on_change callback failed" in line for line in logs.output))
        self.assertTrue(games._watching())

    def test_a_slow_callback_doesnt_stall_the_watcher(self):
        release, got = threading.Event(), []

        def slow(name):
            got.append(name)
            release.wait(WAIT)

        games.start(slow)
        self.src.add(10, "cs2.exe")
        self.assertTrue(wait_for(lambda: got == ["Counter-Strike 2"]))
        self.src.procs = []                               # the callback is still stuck
        self.assertTrue(wait_for(lambda: games.gpu_game() is None))
        n = self.src.list_calls
        self.assertTrue(wait_for(lambda: self.src.list_calls >= n + 3))
        self.assertEqual(got, ["Counter-Strike 2"])
        release.set()
        self.assertTrue(wait_for(lambda: got == ["Counter-Strike 2", None]))

    def test_stop_then_start_again(self):
        got = []
        games.start(got.append)
        games.stop()
        self.assertFalse(games._watching())
        games.start(got.append)
        self.assertTrue(games._watching())
        self.src.add(10, "cs2.exe")
        self.assertTrue(wait_for(lambda: got == ["Counter-Strike 2"]))

    def test_status(self):
        self.src.add(10, "cs2.exe")
        games.gpu_game()
        st = games.status()
        self.assertEqual(st["game"], "Counter-Strike 2")
        self.assertIn("known game", st["why"])
        self.assertFalse(st["watching"])


if __name__ == "__main__":
    unittest.main()
