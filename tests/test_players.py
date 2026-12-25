"""Every main player x every basic command (owner item 5, 2026-11-20: "extensive testing
on all main players I will use like Netflix, Prime, Hotstar, VLC, YouTube", plus
Spotify): the fast lane's choice, the plan tools.py / fastlane build for it, and the keys
control.py really sends, with a fake desktop. Never real keys, windows, media or volume.

World: a fake desktop for control.py (the window in front, window titles, Brave tabs,
full screen per window, every key press). "f" toggles full screen, Esc leaves it.
"""
import unittest
from dataclasses import replace
from unittest import mock

import uiautomation

from jarvis import appvolume, browser, control, eyes, fastlane, media, progress, tools
from jarvis.fastlane import Item, State
from jarvis.media import Session

VK = {"f": 0x46, "esc": 0x1B, "l": 0x4C, "j": 0x4A, "m": 0x4D, "right": 0x27,
      "left": 0x25, "alt": 0x12, "shift": 0x10, "ctrl": 0x11, "enter": 0x0D, "f11": 0x7A,
      "space": 0x20, "k": 0x4B}
NAME = {v: k for k, v in VK.items()}


# ---- the fake desktop -------------------------------------------------------------------

class Tab:
    ControlTypeName = "TabItemControl"

    def __init__(self, world, win, title):
        self.world, self.win, self.title = world, win, title
        self.Name = title + " - Memory usage - 300 MB"

    def GetSelectionItemPattern(self):
        tab = self

        class P:
            IsSelected = False

            def Select(self_):
                tab.world.titles[tab.win.NativeWindowHandle] = tab.title + " - Brave"
                tab.win.Name = tab.title + " - Brave"
        return P()


class Win:
    def __init__(self, hwnd, name, exe):
        self.NativeWindowHandle = hwnd
        self.Name = name
        self.exe = exe
        self.tabs = []


class World:
    """user32 for control.py, plus the desktop's state."""
    def __init__(self):
        self.front = 0
        self.titles, self.exes, self.full = {}, {}, {}
        self.wins: list[Win] = []
        self.pressed = []                 # (hwnd, key name) of every key going down
        self.can_front = True
        self.on_press = None              # hook(world, n) after the nth press
        self.toggle = {}                  # hwnd -> (mod vk or None, vk) for full screen
        self._down = set()

    def window(self, hwnd, title, exe, tabs=()):
        w = Win(hwnd, title, exe)
        self.titles[hwnd], self.exes[hwnd] = title, exe
        w.tabs = [Tab(self, w, t) for t in tabs]
        self.wins.append(w)
        return w

    # user32
    def GetForegroundWindow(self):
        return self.front

    def FindWindowExW(self, *a):
        return 0

    def keybd_event(self, vk, scan, flags, extra):
        if flags == 0:
            self._down.add(vk)
            self.pressed.append((self.front, NAME.get(vk, hex(vk))))
            mod, key = self.toggle.get(self.front, (None, VK["f"]))
            if vk == key and (mod is None or mod in self._down):
                self.full[self.front] = not self.full.get(self.front, False)
            elif vk == VK["esc"]:
                self.full[self.front] = False
            if self.on_press:
                self.on_press(self, len(self.pressed))
        else:
            self._down.discard(vk)

    # helpers patched into control
    def bring(self, hwnd, force=False):
        if self.can_front:
            self.front = hwnd
        return self.can_front

    def app_windows(self, exe):
        return [w for w in self.wins if w.exe == exe]

    def walk(self, win, maxDepth=0):
        return [(t, 1) for t in getattr(win, "tabs", [])]

    def keys(self):
        return [k for _, k in self.pressed]

    def patches(self, youtube=None, spotify=None):
        return [mock.patch.object(control, "user32", self),
                mock.patch.object(control, "_exe", side_effect=lambda h: self.exes.get(h, "")),
                mock.patch.object(control, "_title",
                                  side_effect=lambda h: self.titles.get(h, "")),
                mock.patch.object(control, "_is_full",
                                  side_effect=lambda h: self.full.get(h, False)),
                mock.patch.object(control, "bring_to_front", side_effect=self.bring),
                mock.patch.object(control, "app_windows", side_effect=self.app_windows),
                mock.patch.object(control, "_focus_page"),
                mock.patch.object(control, "_youtube_window", return_value=youtube),
                mock.patch.object(uiautomation, "WalkControl", side_effect=self.walk),
                mock.patch("jarvis.spotify._open_window", return_value=spotify),
                mock.patch.object(control.time, "sleep")]


class Patched:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in reversed(self.patches):
            p.stop()


def desktop(app):
    """A world with that player open (and a WhatsApp Web tab and a YouTube video called
    "... | Prime Video" around, which keys must never reach). (world, patches)."""
    w = World()
    other = w.window(1, "Claude", "claude.exe")
    yt_win = None
    spotify = None
    if app == "youtube":
        yt_win = w.window(10, "SIDEMEN MAFIA IS BACK - YouTube - Brave", "brave.exe",
                          ["SIDEMEN MAFIA IS BACK - YouTube", "WhatsApp"])
    elif app == "netflix":
        w.window(10, "WhatsApp - Brave", "brave.exe", ["WhatsApp", "Netflix"])
    elif app == "prime":
        w.window(10, "WhatsApp - Brave", "brave.exe",
                 ["Invincible Season 5 | Prime Video - YouTube", "WhatsApp",
                  "Prime Video: The Boys"])
    elif app == "hotstar":
        w.window(10, "WhatsApp - Brave", "brave.exe",
                 ["WhatsApp", "Panchayat S3 E1 - Watch on JioHotstar"])
    elif app == "video player":
        w.window(20, "Rick S02E05.mkv - VLC media player", "vlc.exe")
    elif app == "spotify":
        spotify = w.window(30, "Spotify Premium", "spotify.exe")
    w.front = other.NativeWindowHandle
    youtube = (yt_win, yt_win.tabs[0]) if yt_win else None
    return w, Patched(w.patches(youtube=youtube, spotify=spotify))


KEYED = ("youtube", "netflix", "prime", "hotstar", "video player")
EXPECT = {   # app -> action -> keys for full screen / exit / forward 30 / back 30 / mute
    "youtube": {"full_screen": ["f"], "exit_full_screen": ["esc"], "forward": ["l"] * 3,
                "back": ["j"] * 3, "mute": ["m"]},
    "netflix": {"full_screen": ["f"], "exit_full_screen": ["esc"],
                "forward": ["right"] * 3, "back": ["left"] * 3, "mute": ["m"]},
    "prime": {"full_screen": ["f"], "exit_full_screen": ["esc"], "forward": ["right"] * 3,
              "back": ["left"] * 3, "mute": ["m"]},
    "hotstar": {"full_screen": ["f"], "exit_full_screen": ["esc"],
                "forward": ["right"] * 3, "back": ["left"] * 3, "mute": ["m"]},
    "video player": {"full_screen": ["f"], "exit_full_screen": ["esc"],
                     "forward": ["alt", "right"] * 3, "back": ["alt", "left"] * 3,
                     "mute": ["m"]},
    "spotify": {"forward": ["shift", "right"] * 6, "back": ["shift", "left"] * 6},
}


class KeysTest(unittest.TestCase):
    """control.app_control on each player: the right keys, on the right window only."""

    def press(self, app, action, full=False, seconds=None):
        w, p = desktop(app)
        with p:
            if full:
                for h in list(w.titles):
                    w.full[h] = True
            out = control.app_control(app, action, seconds)
        return w, out

    def test_every_player_every_key(self):
        for app, table in EXPECT.items():
            for action, keys in table.items():
                with self.subTest(app=app, action=action):
                    sec = 30 if action in ("forward", "back") else None
                    w, out = self.press(app, action, full=action == "exit_full_screen",
                                        seconds=sec)
                    self.assertIsNone(out)
                    self.assertEqual(w.keys(), keys)
                    # Every key went to that player's window, never Claude's.
                    self.assertTrue(all(h != 1 for h, _ in w.pressed))

    def test_prime_and_hotstar_show_their_own_tab(self):
        for app, title in (("prime", "Prime Video: The Boys - Brave"),
                           ("hotstar", "Panchayat S3 E1 - Watch on JioHotstar - Brave")):
            w, _ = self.press(app, "mute")
            self.assertEqual(w.titles[10], title)        # not the "| Prime Video" YouTube

    def test_full_screen_is_never_pressed_twice(self):
        for app in KEYED:
            with self.subTest(app=app):
                w, out = self.press(app, "full_screen", full=True)
                self.assertEqual(out, "It's already full screen.")
                self.assertEqual(w.keys(), [])
                w, out = self.press(app, "exit_full_screen", full=False)
                self.assertEqual(out, "It isn't full screen.")
                self.assertEqual(w.keys(), [])

    def test_exit_full_screen_in_brave_mode_uses_f11_but_never_in_the_player(self):
        for app in ("prime", "hotstar", "netflix"):
            w, p = desktop(app)
            with p:
                w.full[10] = True
                w.toggle[10] = (None, VK["f11"])
                w.on_press = lambda world, n: world.full.__setitem__(10, True) \
                    if n == 1 else None                 # Esc didn't leave Brave's F11 mode
                control.app_control(app, "exit_full_screen")
            self.assertEqual(w.keys(), ["esc", "f11"], app)
        w, p = desktop("video player")
        with p:
            w.full[20] = True
            w.on_press = lambda world, n: world.full.__setitem__(20, True)
            control.app_control("video player", "exit_full_screen")
        self.assertEqual(w.keys(), ["esc"])

    def test_other_players_get_their_own_full_screen_key(self):
        w = World()
        w.window(1, "Claude", "claude.exe")
        w.window(21, "Movie.mkv - MPC-HC", "mpc-hc64.exe")
        w.toggle[21] = (VK["alt"], VK["enter"])
        w.front = 1
        with Patched(w.patches()):
            out = control.app_control("video player", "full_screen")
        self.assertIsNone(out)
        self.assertEqual(w.keys(), ["alt", "enter"])
        self.assertTrue(w.full[21])

    def test_the_tab_changed_before_the_press(self):
        """He switched to WhatsApp Web as Jarvis focused the page: nothing pressed."""
        for app in ("prime", "hotstar", "netflix"):
            w, p = desktop(app)
            with p:
                control._focus_page.side_effect = lambda win: w.titles.__setitem__(
                    10, "WhatsApp - Brave")
                with self.assertRaisesRegex(RuntimeError, "tab changed"):
                    control.app_control(app, "forward", 30)
            self.assertEqual(w.keys(), [], app)

    def test_the_tab_changed_during_a_seek(self):
        for app in ("prime", "hotstar", "youtube", "netflix"):
            w, p = desktop(app)
            with p:
                w.on_press = lambda world, n: world.titles.__setitem__(10, "WhatsApp - Brave")
                with self.assertRaisesRegex(RuntimeError, "tab changed"):
                    control.app_control(app, "forward", 30)
            self.assertEqual(w.keys(), ["right" if app != "youtube" else "l"], app)

    def test_a_youtube_video_named_prime_video_is_not_prime(self):
        w, p = desktop("prime")
        with p:
            w.titles[10] = "Invincible Season 5 | Prime Video - YouTube - Brave"
            w.front = 10
            with self.assertRaisesRegex(RuntimeError, "tab changed"):
                control._press(10, [], "right", 1, site="prime")
        self.assertEqual(w.keys(), [])

    def test_another_app_in_front_is_never_keyed(self):
        for app in KEYED + ("spotify",):
            w, p = desktop(app)
            w.can_front = False
            with p:
                with self.assertRaises(RuntimeError):
                    control.app_control(app, "forward", 30)
            self.assertEqual(w.keys(), [], app)

    def test_the_app_left_the_front_mid_seek(self):
        w, p = desktop("video player")
        with p:
            w.on_press = lambda world, n: setattr(world, "front", 1) if n == 2 else None
            with self.assertRaisesRegex(RuntimeError, "isn't in front"):
                control.app_control("video player", "back", 30)
        self.assertEqual(w.keys(), ["alt", "left"])

    def test_not_open(self):
        for app, msg in (("prime", "Prime Video isn't open"),
                         ("hotstar", "JioHotstar isn't open")):
            w = World()
            w.window(1, "Claude", "claude.exe")
            with Patched(w.patches()):
                with self.assertRaisesRegex(RuntimeError, msg):
                    control.app_control(app, "mute")

    def test_pick_app_and_sites(self):
        self.assertEqual(control.pick_app("brave", "full_screen",
                                          "Prime Video: The Boys - Brave"), "prime")
        self.assertEqual(control.pick_app("youtube", "forward",
                                          "Panchayat - JioHotstar - Brave"), "hotstar")
        self.assertEqual(control.pick_app("brave", "full_screen",
                                          "Invincible | Prime Video - YouTube - Brave"),
                         "youtube")
        self.assertEqual(control.pick_app("prime", "mute", "Netflix - Brave"), "prime")
        self.assertEqual(control.pick_app("brave", "reload",
                                          "Prime Video: The Boys - Brave"), "brave")
        self.assertEqual(control.describe("prime", "forward", 30), "forward 30 s")
        with self.assertRaisesRegex(control.BadKeys, "Prime Video has no next episode"):
            control.describe("prime", "next_episode")
        self.assertEqual(control.site_of_title("Netflix - Brave"), "netflix")
        self.assertIsNone(control.site_of_title("Amazon.in : wide angle lens - Brave"))


# ---- the whole lane per player: decide -> plan -> what runs ------------------------------

class FakeSessions:
    def __init__(self, sessions):
        self._s = list(sessions)
        self.done = []

    def sessions(self):
        return list(self._s)

    def act(self, cmd, s):
        self.done.append((cmd, s.title))
        now = {"pause": "Paused", "play": "Playing"}.get(cmd)      # Windows' list follows
        self._s = [replace(x, status=now) if now and x == s else x for x in self._s]
        return True

    def pause(self, ss):
        return sum(self.act("pause", s) for s in ss)


SESSION = {"youtube": ("Brave", "SIDEMEN MAFIA IS BACK"), "netflix": ("Brave", "Netflix"),
           "prime": ("Brave", "The Boys"), "hotstar": ("Brave", "Panchayat"),
           "spotify": ("Spotify.exe", "You")}
FRONT = {"youtube": ("brave.exe", "SIDEMEN MAFIA IS BACK - YouTube - Brave",
                     "youtube.com/watch?v=abc"),
         "netflix": ("brave.exe", "Netflix - Brave", "netflix.com/watch/81234567"),
         "prime": ("brave.exe", "Prime Video: The Boys - Brave", "primevideo.com/detail/0A"),
         "hotstar": ("brave.exe", "Panchayat - Watch on JioHotstar - Brave",
                     "hotstar.com/in/shows/panchayat/1/watch"),
         "spotify": ("spotify.exe", "Spotify Premium", ""),
         "vlc": ("vlc.exe", "Rick S02E05.mkv - VLC media player", "")}
SPOKEN = {"youtube": "youtube", "netflix": "netflix", "prime": "prime video",
          "hotstar": "hotstar", "spotify": "spotify", "vlc": "vlc"}
PLAYERS = list(FRONT)
CONTROL_APP = {"vlc": "video player"}


def state_for(app, status="Playing"):
    """That player alone, in front; VLC isn't in Windows' list."""
    exe, title, url = FRONT[app]
    items = ()
    if app in SESSION:
        a, t = SESSION[app]
        items = (Item(a, status, t, app, Session(a, status, t)),)
    return State(items, exe, title, url, app == "vlc", True, 1.0)


class LaneTest(unittest.TestCase):
    def run_cmd(self, text, app, status="Playing"):
        """decide, build the plan the way tools.py / fastlane do, run it; every exit to
        the world faked. Returns (hit, record)."""
        state = state_for(app, status)
        hit = fastlane.decide(text, None, state)
        rec = {"hit": hit}
        if hit is None:
            return hit, rec
        sessions = [s.raw for s in state.sessions]
        fake = FakeSessions(sessions)
        titles = [FRONT[app][1]] if FRONT[app][0] == "brave.exe" else []
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        t.ducker = mock.Mock()
        t.ducker.app_level.return_value = (0.5, 0.4)
        t.heard = text
        t.screen_allowed = False
        t.cancel = None

        def play_session(ms, s):
            rec.setdefault("shown", []).append(s.title)
            ms.act("play", s)
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(fastlane, "_top_windows",
                                  return_value=[(5, "brave.exe", x) for x in titles]), \
                mock.patch("jarvis.control._exe", return_value=FRONT[app][0]), \
                mock.patch("jarvis.control._title", return_value=FRONT[app][1]), \
                mock.patch("jarvis.control.player_playing", return_value=False), \
                mock.patch("jarvis.control.player_play_pause",
                           return_value=None) as ppp, \
                mock.patch("jarvis.control.app_control", return_value=None) as ac, \
                mock.patch.object(browser, "play_session", side_effect=play_session), \
                mock.patch.object(browser, "brave_tabs", return_value=[]), \
                mock.patch.object(browser, "netflix_full_screen", return_value=None) as nfs, \
                mock.patch.object(browser, "player_full_screen", return_value=None) as pfs, \
                mock.patch.object(appvolume, "set_level", return_value=(20, 40)) as sl, \
                mock.patch.object(tools, "system_volume", return_value=0.5) as sv, \
                mock.patch.object(tools, "_tap") as tap:
            fastlane.enable({})
            try:
                plan = fastlane.plan(*hit) if hit[0] == "fast_media" else t.plan(*hit)
                rec["out"] = plan.run()
                rec["label"] = plan.label            # the run fills in "(was N%)"
            finally:
                fastlane.disable()
        rec.update(done=fake.done, player=ppp.call_args_list, control=ac.call_args_list,
                   netflix_full=nfs.call_count, player_full=pfs.call_args_list,
                   slider=sl.call_args_list, pc=sv.call_args_list, tap=tap.call_args_list)
        return hit, rec

    def test_pause(self):
        for app in PLAYERS:
            for text in ("pause", f"pause {SPOKEN[app]}"):
                with self.subTest(app=app, text=text):
                    _, r = self.run_cmd(text, app)
                    self.assertIsNone(r["out"])
                    if app == "vlc":
                        self.assertEqual(r["player"], [mock.call("pause")])
                    else:
                        self.assertEqual(r["done"], [("pause", SESSION[app][1])])

    def test_resume(self):
        for app in PLAYERS:
            for text in ("resume", f"resume {SPOKEN[app]}", "play it"):
                with self.subTest(app=app, text=text):
                    _, r = self.run_cmd(text, app, status="Paused")
                    self.assertIsNone(r["out"])
                    if app == "vlc":
                        self.assertEqual(r["player"], [mock.call("play")])
                        continue
                    self.assertEqual(r["done"], [("play", SESSION[app][1])])
                    if app != "spotify":                     # a video: shown, checked
                        self.assertEqual(r["shown"], [SESSION[app][1]])
                    self.assertEqual(r["netflix_full"], 1 if app == "netflix" else 0)

    def test_next_and_previous(self):
        want = {"spotify": True, "youtube": True}
        for app in PLAYERS:
            for lane in ("next", "previous"):
                with self.subTest(app=app, lane=lane):
                    hit, r = self.run_cmd(lane, app)
                    if app in want:
                        self.assertEqual(r["done"], [(lane, SESSION[app][1])])
                    elif app == "netflix" and lane == "next":
                        self.assertEqual(r["control"],
                                         [mock.call("netflix", "next_episode", None, None)])
                    else:
                        self.assertIsNone(hit)              # Claude / the screen decides

    def test_next_episode(self):
        for app in PLAYERS:
            with self.subTest(app=app):
                hit = fastlane.decide("next episode", None, state_for(app))
                if app == "netflix":
                    self.assertEqual(hit, ("app_control", {"app": "netflix",
                                                           "action": "next_episode"}))
                elif app == "vlc":
                    self.assertEqual(hit, ("next_episode", {}))
                else:
                    self.assertIsNone(hit)

    def test_keys_per_player(self):
        cmds = {"full screen": ("full_screen", None), "exit full screen":
                ("exit_full_screen", None), "skip 30 seconds": ("forward", 30),
                "rewind 30 seconds": ("back", 30)}
        for app in PLAYERS:
            for text, (action, sec) in cmds.items():
                with self.subTest(app=app, text=text):
                    hit, r = self.run_cmd(text, app)
                    if app == "spotify" and action in ("full_screen", "exit_full_screen"):
                        self.assertIsNone(hit)
                        continue
                    capp = CONTROL_APP.get(app, app)
                    self.assertEqual(len(r["control"]), 1)
                    args = r["control"][0].args
                    self.assertEqual(args[:2], (capp, action))
                    if sec:
                        self.assertEqual(args[2], sec)

    def test_mute(self):
        for app in PLAYERS:
            with self.subTest(app=app):
                hit, r = self.run_cmd(f"mute {SPOKEN[app]}", app)
                if app == "spotify":
                    self.assertIsNone(hit)
                    continue
                self.assertEqual(r["control"][0].args[:2],
                                 (CONTROL_APP.get(app, app), "mute"))
        _, r = self.run_cmd("mute", "prime")                  # nothing named: the PC
        self.assertEqual(len(r["tap"]), 1)
        self.assertEqual(r["control"], [])

    def test_volume_is_the_apps_own_slider(self):
        exes = {"spotify": {"spotify.exe"}, "vlc": {"vlc.exe"}}
        for app in PLAYERS:
            with self.subTest(app=app):
                _, r = self.run_cmd(f"{SPOKEN[app]} volume 40", app)
                self.assertIsNone(r["out"])
                self.assertEqual(r["pc"], [])
                (got_exes, level, step), kw = r["slider"][0].args, r["slider"][0].kwargs
                self.assertEqual(level, 0.4)
                self.assertTrue(got_exes == exes.get(app) or "brave.exe" in got_exes)
                self.assertIn("(was 20%)", r["label"])
        _, r = self.run_cmd("volume up", "prime")             # nothing named: the PC
        self.assertEqual(r["slider"], [])
        self.assertEqual(len(r["pc"]), 2)

    def test_second_hearing_and_tv_lines_per_player(self):
        for app in PLAYERS:
            s = state_for(app)
            self.assertIsNone(fastlane.decide("pause", "he said pause", s), app)
            self.assertIsNone(fastlane.decide("skip 30 seconds", "skip 20 seconds", s), app)
            for line in ("he said pause", "don't stop me now", "next time",
                         "volume of sales"):
                self.assertIsNone(fastlane.decide(line, None, s), (app, line))


# ---- Prime Video / JioHotstar: play, full screen ----------------------------------------

class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class PlayerFullScreenTest(unittest.TestCase):
    def run_full(self, site, title, url, full=False, takes=True, eyes_on=True,
                 eyes_work=False, late=False):
        w = World()
        win = w.window(10, title, "brave.exe")
        w.front = 10
        w.full[10] = full
        if not takes:
            w.toggle[10] = (None, 0x01)                     # "f" does nothing
        if late:
            # "f" takes effect only after the check gave up once.
            w.toggle[10] = (None, 0x01)
            calls = {"n": 0}

            def is_full(h):
                calls["n"] += 1
                if calls["n"] > 3:
                    w.full[10] = True
                return w.full.get(h, False)
        clock = Clock()

        def fallback(job, hwnd, check=None, page_ok=None, what=""):
            fallback.page_ok = page_ok
            if eyes_work:
                w.full[10] = True
            return bool(check()), eyes.Result(ok=eyes_work)
        fallback.page_ok = None
        with Patched(w.patches()), \
                mock.patch.object(browser, "front_page",
                                  return_value={"win": win, "url": url}), \
                mock.patch.object(eyes, "get", return_value=object() if eyes_on else None), \
                mock.patch.object(eyes, "fallback", side_effect=fallback) as fb, \
                mock.patch.object(progress, "say"):
            if late:
                control._is_full.side_effect = is_full
            out = browser.player_full_screen(site, sleep=clock.sleep, clock=clock.monotonic)
        return out, w, fb, fallback.page_ok

    def test_key_then_checked(self):
        for site, title, url in (("prime", "Prime Video: The Boys - Brave",
                                  "primevideo.com/detail/0ABC"),
                                 ("hotstar", "Panchayat - Watch on JioHotstar - Brave",
                                  "jiohotstar.com/in/shows/panchayat/1/watch"),
                                 ("prime", "Watch The Boys | Prime Video - Brave",
                                  "amazon.in/gp/video/detail/B0ABC")):
            out, w, fb, _ = self.run_full(site, title, url)
            self.assertIsNone(out, site)
            self.assertEqual(w.keys(), ["f"], site)
            fb.assert_not_called()

    def test_already_full_is_never_toggled(self):
        out, w, _, _ = self.run_full("prime", "Prime Video: The Boys - Brave",
                                     "primevideo.com/detail/0ABC", full=True)
        self.assertIsNone(out)
        self.assertEqual(w.keys(), [])
        out, w, _, _ = self.run_full("hotstar", "Panchayat - JioHotstar - Brave", "",
                                     full=True)                 # address bar hidden
        self.assertIsNone(out)
        self.assertEqual(w.keys(), [])

    def test_late_full_screen_is_not_pressed_again(self):
        out, w, fb, _ = self.run_full("prime", "Prime Video: The Boys - Brave",
                                      "primevideo.com/detail/0ABC", late=True)
        self.assertIsNone(out)
        self.assertEqual(w.keys(), ["f"])
        fb.assert_not_called()

    def test_eyes_when_the_key_does_nothing(self):
        out, w, fb, page_ok = self.run_full("hotstar", "Panchayat - JioHotstar - Brave",
                                            "hotstar.com/in/shows/panchayat/1/watch",
                                            takes=False, eyes_work=True)
        self.assertIsNone(out)
        self.assertEqual(w.keys(), ["f", "f"])                   # two tries, never on full
        self.assertIs(page_ok, browser.hotstar_page_ok)
        out, w, fb, _ = self.run_full("prime", "Prime Video: The Boys - Brave",
                                      "primevideo.com/detail/0ABC", takes=False,
                                      eyes_on=False)
        self.assertEqual(out, "Prime Video is playing, but I couldn't make it full screen.")
        fb.assert_not_called()

    def test_wrong_pages_are_never_keyed(self):
        for site, title, url in (
                ("prime", "Invincible | Prime Video - YouTube - Brave",
                 "youtube.com/watch?v=1"),
                ("prime", "Prime Video: Account - Brave", "primevideo.com/settings/account"),
                ("prime", "Amazon.in Shopping - Brave", "amazon.in/s?k=lens"),
                ("hotstar", "JioHotstar Subscribe - Brave", "jiohotstar.com/subscribe"),
                ("hotstar", "WhatsApp - Brave", "web.whatsapp.com")):
            out, w, fb, _ = self.run_full(site, title, url)
            self.assertIsNotNone(out, (site, url))
            self.assertEqual(w.keys(), [], (site, url))
            fb.assert_not_called()

    def test_never_raises(self):
        with mock.patch.object(browser, "_site_in_front", side_effect=OSError("boom")), \
                mock.patch.object(progress, "say"):
            self.assertIn("couldn't", browser.player_full_screen("prime"))
        self.assertIn("couldn't", browser.player_full_screen("disney"))


class PlaySessionTest(unittest.TestCase):
    class MS:
        def __init__(self, start_on_play=True, start_on_key=False):
            self.state = "Paused"
            self.start_on_play = start_on_play
            self.done = []

        def sessions(self):
            return [Session("Brave", self.state, "Prime Video: The Boys")]

        def act(self, cmd, s):
            self.done.append(cmd)
            if cmd == "play" and self.start_on_play:
                self.state = "Playing"
            return True

    def run_play(self, ms, key_starts=False, eyes_work=False):
        s = Session("Brave", "Paused", "Prime Video: The Boys")
        self.assertEqual(s.site, "prime video")
        win = Win(10, "Prime Video: The Boys - Brave", "brave.exe")
        keys = []

        def press(w, vk):
            keys.append(vk)
            if key_starts:
                ms.state = "Playing"
            return True

        def fallback(job, hwnd, check=None, page_ok=None, what=""):
            fallback.job, fallback.page_ok = job, page_ok
            if eyes_work:
                ms.state = "Playing"
            return bool(check()), eyes.Result(ok=eyes_work)
        clock = Clock()
        with mock.patch.object(browser, "show_session", return_value=win), \
                mock.patch.object(browser, "_bring_up", return_value=True), \
                mock.patch.object(browser, "_press_page_key", side_effect=press), \
                mock.patch.object(browser.time, "sleep", side_effect=clock.sleep), \
                mock.patch.object(browser.time, "monotonic", side_effect=clock.monotonic), \
                mock.patch.object(eyes, "fallback", side_effect=fallback):
            out = browser.play_session(ms, s)
        return out, keys, fallback

    def test_windows_play_works(self):
        ms = self.MS()
        out, keys, _ = self.run_play(ms)
        self.assertIsNone(out)
        self.assertEqual(ms.done, ["play"])
        self.assertEqual(keys, [])

    def test_its_own_key_is_space_not_youtubes_k(self):
        ms = self.MS(start_on_play=False)
        out, keys, _ = self.run_play(ms, key_starts=True)
        self.assertIsNone(out)
        self.assertEqual(keys, [0x20])

    def test_eyes_on_its_own_pages(self):
        ms = self.MS(start_on_play=False)
        out, keys, fb = self.run_play(ms, eyes_work=True)
        self.assertIsNone(out)
        self.assertIs(fb.page_ok, browser.prime_page_ok)
        self.assertIn("Prime Video", fb.job)

    def test_show_session_finds_the_site_tab(self):
        tab = mock.Mock()
        win = Win(10, "WhatsApp - Brave", "brave.exe")
        with mock.patch.object(browser, "find_tab", return_value=None), \
                mock.patch("jarvis.control._site_tab", return_value=(win, tab)), \
                mock.patch.object(browser, "bring_to_front") as front:
            got = browser.show_session(Session("Brave", "Paused", "JioHotstar"))
        self.assertIs(got, win)
        tab.GetSelectionItemPattern.return_value.Select.assert_called_once()
        front.assert_called_once_with(10)


class PageTest(unittest.TestCase):
    def test_site_urls(self):
        su, ok = browser.site_url, browser.site_url_ok
        self.assertEqual(su("primevideo.com/detail/0ABC/ref=atv"), "prime")
        self.assertEqual(su("https://www.amazon.in/gp/video/detail/B0X"), "prime")
        self.assertEqual(su("amazon.com/The-Boys-Season-4/dp/B0CX"), "prime")
        self.assertIsNone(su("amazon.in/s?k=lens"))
        self.assertEqual(su("hotstar.com/in/shows/x/1/watch"), "hotstar")
        self.assertEqual(su("www.jiohotstar.com/in/movies/y/2"), "hotstar")
        self.assertEqual(su("youtube.com/watch?v=1"), "youtube")
        self.assertEqual(su("netflix.com/watch/1"), "netflix")
        self.assertTrue(ok("prime", "primevideo.com/detail/0ABC"))
        for bad in ("primevideo.com/settings/account", "primevideo.com/signin",
                    "amazon.in/gp/video/settings", "amazon.in/ap/signin"):
            self.assertFalse(ok("prime", bad), bad)
        self.assertTrue(ok("hotstar", "jiohotstar.com/in/shows/x/1/watch"))
        for bad in ("jiohotstar.com/subscribe", "hotstar.com/in/my-account",
                    "jiohotstar.com/in/paywall"):
            self.assertFalse(ok("hotstar", bad), bad)


if __name__ == "__main__":
    unittest.main()
