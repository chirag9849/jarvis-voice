"""The fast lane for basic player commands (owner item 5, 2026-11-20): the words, the
target, the second hearing, TV lines, timing, the snapshot and the fast_media plan.
Fakes only: no real media sessions, windows, keys or volume."""
import logging
import unittest
from dataclasses import replace
from unittest import mock

from jarvis import browser, control, fastlane, media, tools
from jarvis.fastlane import Item, State
from jarvis.media import Session


def item(app, status, title, site, artist=""):
    return Item(app, status, title, site, Session(app, status, title, artist))


def on(x):
    return item(x.app, "Playing", x.title, x.site)


def off(x):
    return item(x.app, "Paused", x.title, x.site)


YT = item("Brave", "Playing", "SIDEMEN MAFIA IS BACK", "youtube")
NF = item("Brave", "Playing", "Netflix", "netflix")
PV = item("Brave", "Playing", "The Boys", "prime")
HS = item("Brave", "Playing", "Panchayat", "hotstar")
SP = item("Spotify.exe", "Playing", "You", "spotify", "Don Toliver")
ODD = item("Brave", "Playing", "Some clip", "browser")


def st(*items, exe="explorer.exe", title="", url="", player=False, ok=True):
    return State(tuple(items), exe, title, url, player, ok, 1.0)


def brave(title, url=""):
    return dict(exe="brave.exe", title=title + " - Brave", url=url)


YT_FRONT = brave("SIDEMEN MAFIA IS BACK - YouTube", "youtube.com/watch?v=abc")
NF_FRONT = brave("Netflix", "netflix.com/watch/81234567?trackId=1")
PV_FRONT = brave("Prime Video: The Boys", "primevideo.com/detail/0ABC/ref=atv_hm")
HS_FRONT = brave("Panchayat S3 E1 - Watch on JioHotstar", "jiohotstar.com/in/shows/x/1/watch")


def d(text, state, alt=None):
    return fastlane.decide(text, alt, state)


class WordsTest(unittest.TestCase):
    def test_requests_and_their_other_ways(self):
        cases = {
            "pause": ("pause", None), "Hey Jarvis, pause the video.": ("pause", None),
            "stop it": ("pause", None), "pause Netflix": ("pause", "netflix"),
            "Hotstar pause": ("pause", "hotstar"), "pause prime video": ("pause", "prime"),
            "pause amazon prime": ("pause", "prime"), "video roko": ("pause", None),
            "pause karo": ("pause", None), "stop the music": ("pause", None),
            "resume": ("play", None), "unpause": ("play", None),
            "continue watching": ("play", None), "play it again": ("play", None),
            "resume jio hotstar": ("play", "hotstar"), "play netflix": ("play", "netflix"),
            "chala do": ("play", None), "next": ("next", None),
            "next song": ("next", None), "skip this song": ("next", None),
            "agla gaana chalao": ("next", None), "play the next video": ("next", None),
            "previous": ("previous", None), "previous song on spotify": ("previous", "spotify"),
            "go back to the previous song": ("previous", None),
            "next episode": ("next_episode", None),
            "play the next episode on netflix": ("next_episode", "netflix"),
            "agla episode chalao": ("next_episode", None),
            "mute": ("mute", None), "unmute youtube": ("mute", "youtube"),
            "mute the video": ("mute", None), "awaaz band karo": ("mute", None),
            "full screen": ("full_screen", None), "make it full screen": ("full_screen", None),
            "go fullscreen": ("full_screen", None), "Hotstar full screen": ("full_screen", "hotstar"),
            "full screen on prime": ("full_screen", "prime"), "full screen karo": ("full_screen", None),
            "exit full screen": ("exit_full_screen", None),
            "leave full screen on netflix": ("exit_full_screen", "netflix"),
            "normal screen": ("exit_full_screen", None),
            "skip 30 seconds": ("forward", None), "forward 10 seconds": ("forward", None),
            "fast forward": ("forward", None), "thirty seconds forward": ("forward", None),
            "rewind 10 seconds": ("back", None), "go back 2 minutes": ("back", None),
            "rewind": ("back", None), "10 seconds peeche karo": ("back", None),
            "volume up": ("volume", None), "turn it down": ("volume", None),
            "louder": ("volume", None), "youtube volume 40": ("volume", "youtube"),
            "set the volume to fifty percent": ("volume", None),
            "turn netflix down": ("volume", "netflix"),
            "increase the volume of hotstar": ("volume", "hotstar"),
            "awaaz kam karo": ("volume", None), "set spotify to 30%": ("volume", "spotify"),
        }
        for text, (lane, app) in cases.items():
            r = fastlane.parse(text)
            self.assertIsNotNone(r, text)
            self.assertEqual((r.lane, r.app), (lane, app), text)

    def test_numbers(self):
        self.assertEqual(fastlane.parse("skip 30 seconds").value, 30)
        self.assertEqual(fastlane.parse("go back 2 minutes").value, 120)
        self.assertEqual(fastlane.parse("thirty seconds forward").value, 30)
        self.assertEqual(fastlane.parse("rewind").value, 10)
        v = fastlane.parse("set the volume to fifty percent")
        self.assertEqual((v.direction, v.value), ("set", 50))
        self.assertEqual(fastlane.parse("volume up").direction, "up")
        self.assertIsNone(fastlane.parse("volume 150"))

    def test_tv_lines_and_talk_never_match(self):
        for text in ("he said pause", "don't stop me now", "next time", "volume of sales",
                     "pause for a moment and think", "band", "the next big thing",
                     "I'll skip it", "stop", "he's so loud", "turn it into a movie",
                     "full screen of text", "skip the intro", "play some music",
                     "play despacito", "next week we go", "we need to rewind the tape",
                     "mute point", "don't pause", "can't stop won't stop",
                     "the volume is too low today", "previously on", "skip school"):
            r = fastlane.parse(text)
            if text == "stop":                   # a bare "stop" is the old fast pause
                self.assertEqual(r.lane, "pause")
                continue
            self.assertIsNone(r, text)
            self.assertIsNone(d(text, st(YT)), text)


class TargetTest(unittest.TestCase):
    def test_one_thing_playing(self):
        for x in (YT, NF, PV, HS, SP):
            self.assertEqual(d("pause", st(x, off(SP) if x is not SP else off(YT))),
                             ("media", {"action": "pause"}), x)

    def test_two_playing_and_nothing_named_falls_back(self):
        self.assertIsNone(d("pause", st(YT, SP)))
        self.assertIsNone(d("next", st(NF, PV)))
        self.assertIsNone(d("skip 30 seconds", st(YT, SP)))
        self.assertIsNone(d("full screen", st(YT, PV)))
        self.assertIsNone(d("full screen", st(YT, ODD)))          # an unknown video too
        self.assertIsNone(d("resume", st(off(YT), off(SP))))

    def test_kind_picks_one_of_two(self):
        self.assertEqual(d("pause the music", st(YT, SP)),
                         ("media", {"action": "pause", "app": "spotify"}))
        self.assertEqual(d("pause the video", st(YT, SP)),
                         ("media", {"action": "pause", "app": "youtube"}))
        self.assertEqual(d("full screen", st(YT, SP)),
                         ("app_control", {"app": "youtube", "action": "full_screen"}))

    def test_named_app(self):
        self.assertEqual(d("pause netflix", st(NF, SP)),
                         ("media", {"action": "pause", "app": "netflix"}))
        # Prime Video's session title doesn't say Prime: the exact session, fast_media.
        self.assertEqual(d("pause prime", st(PV, SP)),
                         ("fast_media", {"app": "prime", "action": "pause",
                                         "title": "The Boys"}))
        self.assertEqual(d("pause hotstar", st(HS, YT)),
                         ("fast_media", {"app": "hotstar", "action": "pause",
                                         "title": "Panchayat"}))
        self.assertIsNone(d("pause hotstar", st(YT, SP)))         # Hotstar isn't playing
        self.assertIsNone(d("play youtube", st(YT)))              # already playing
        self.assertEqual(d("resume spotify", st(off(SP), off(YT))),
                         ("media", {"action": "play", "app": "spotify"}))

    def test_play_needs_one_paused(self):
        self.assertEqual(d("resume", st(off(PV))), ("media", {"action": "play"}))
        self.assertIsNone(d("resume", st(off(PV), YT)))
        self.assertIsNone(d("resume", st()))                       # nothing paused: Claude
        self.assertEqual(d("play the video", st(off(YT), off(SP))),
                         ("media", {"action": "play", "app": "youtube"}))

    def test_next_and_previous_per_player(self):
        self.assertEqual(d("next song", st(SP)), ("media", {"action": "next"}))
        self.assertEqual(d("previous", st(SP)), ("media", {"action": "previous"}))
        self.assertEqual(d("next", st(YT)), ("media", {"action": "next"}))
        self.assertEqual(d("next", st(NF)),
                         ("app_control", {"app": "netflix", "action": "next_episode"}))
        self.assertIsNone(d("previous", st(NF)))
        self.assertIsNone(d("next", st(PV)))
        self.assertIsNone(d("next", st(HS)))
        self.assertIsNone(d("next", st(ODD)))                     # unknown site

    def test_next_episode(self):
        self.assertEqual(d("next episode", st(NF)),
                         ("app_control", {"app": "netflix", "action": "next_episode"}))
        self.assertEqual(d("next episode", st(player=True)), ("next_episode", {}))
        self.assertEqual(d("next episode", st(off(NF), **NF_FRONT)),
                         ("app_control", {"app": "netflix", "action": "next_episode"}))
        self.assertIsNone(d("next episode", st(PV)))
        self.assertIsNone(d("next episode", st(YT)))

    def test_keys_go_to_the_player_in_front(self):
        for front, app in ((YT_FRONT, "youtube"), (NF_FRONT, "netflix")):
            self.assertEqual(d("full screen", st(SP, **front)),
                             ("app_control", {"app": app, "action": "full_screen"}))
        for front, app in ((PV_FRONT, "prime"), (HS_FRONT, "hotstar")):
            self.assertEqual(d("full screen", st(SP, **front)),
                             ("fast_media", {"app": app, "action": "full_screen"}))
        self.assertEqual(d("skip 30 seconds", st(exe="vlc.exe", title="x.mkv", player=True)),
                         ("app_control", {"app": "video player", "action": "forward",
                                          "seconds": 30}))
        self.assertEqual(d("rewind 20 seconds", st(exe="spotify.exe", title="Spotify")),
                         ("app_control", {"app": "spotify", "action": "back", "seconds": 20}))

    def test_front_page_must_be_a_player(self):
        # YouTube's home, Amazon's shop and Prime Video's account page aren't players.
        for front in (brave("YouTube", "youtube.com/"),
                      brave("Amazon.in : wide angle lens", "amazon.in/s?k=lens"),
                      brave("Prime Video: Account", "primevideo.com/settings/account"),
                      brave("Invincible | Prime Video - YouTube", "youtube.com/feed")):
            self.assertIsNone(d("full screen", st(**front)), front)
        # A YouTube video called "... | Prime Video" is YouTube.
        yt = brave("Invincible Season 5 | Prime Video - YouTube", "youtube.com/watch?v=1")
        self.assertEqual(d("full screen", st(**yt)),
                         ("app_control", {"app": "youtube", "action": "full_screen"}))
        # Full screen hides the address bar: the title decides.
        self.assertEqual(d("exit full screen", st(**brave("Prime Video: The Boys"))),
                         ("fast_media", {"app": "prime", "action": "exit_full_screen"}))

    def test_seek_seconds_are_what_the_presses_do(self):
        self.assertEqual(d("skip 25 seconds", st(YT))[1]["seconds"], 30)
        self.assertEqual(d("skip 10 minutes", st(YT))[1]["seconds"], 600)   # the box: 300 s at most
        self.assertEqual(d("skip 3 seconds", st(SP))[1]["seconds"], 5)
        self.assertEqual(d("forward 45 seconds", st(PV))[1],
                         {"app": "prime", "action": "forward", "value": 50})

    def test_spotify_has_no_full_screen_or_mute_key(self):
        self.assertIsNone(d("full screen", st(SP)))
        self.assertIsNone(d("mute spotify", st(SP)))
        self.assertIsNone(d("spotify full screen", st(SP)))

    def test_mute(self):
        self.assertEqual(d("mute", st(YT, SP)), ("media", {"action": "mute"}))
        self.assertEqual(d("mute netflix", st(NF)),
                         ("app_control", {"app": "netflix", "action": "mute"}))
        self.assertEqual(d("mute hotstar", st(HS)),
                         ("fast_media", {"app": "hotstar", "action": "mute"}))
        self.assertEqual(d("mute vlc", st(player=True)),
                         ("app_control", {"app": "video player", "action": "mute"}))

    def test_volume(self):
        self.assertEqual(d("volume up", st(YT, SP)), ("volume", {"direction": "up"}))
        self.assertEqual(d("set the volume to 30", st()),
                         ("volume", {"direction": "set", "level": 30}))
        self.assertEqual(d("youtube volume 40", st(YT)),
                         ("volume", {"direction": "set", "level": 40, "app": "youtube"}))
        self.assertEqual(d("turn spotify down", st(SP)),
                         ("volume", {"direction": "down", "app": "spotify"}))
        self.assertEqual(d("vlc volume 70", st(player=True)),
                         ("volume", {"direction": "set", "level": 70, "app": "vlc"}))
        # Prime / Hotstar: Brave's slider until tools.volume_app knows their names.
        hit = d("prime volume 40", st(PV))
        self.assertEqual(hit[0], "volume")
        self.assertIn(hit[1]["app"], ("brave", "prime video"))
        self.assertIn("brave.exe", tools.volume_app(hit[1]["app"])[0])
        self.assertEqual(d("turn the video up", st(NF, SP)),
                         ("volume", {"direction": "up", "app": "netflix"}))
        self.assertIsNone(d("turn the video up", st(NF, YT)))

    def test_vlc(self):
        vlc = dict(exe="vlc.exe", title="Rick S02E05.mkv - VLC media player", player=True)
        self.assertEqual(d("pause", st(**vlc)), ("media", {"action": "pause", "app": "vlc"}))
        self.assertEqual(d("resume", st(**vlc)), ("media", {"action": "play", "app": "vlc"}))
        self.assertEqual(d("pause vlc", st(SP, player=True)),
                         ("media", {"action": "pause", "app": "vlc"}))
        self.assertEqual(d("full screen", st(**vlc)),
                         ("app_control", {"app": "video player", "action": "full_screen"}))
        # VLC isn't in Windows' list: "pause" with nothing listed and a player open.
        self.assertEqual(d("pause", st(off(SP), player=True)), ("media", {"action": "pause"}))
        self.assertIsNone(d("pause", st(off(SP))))
        self.assertIsNone(d("pause vlc", st(SP)))                  # no player open

    def test_sessions_unreadable(self):
        self.assertIsNone(d("pause", st(ok=False)))
        self.assertEqual(d("volume up", st(ok=False)), ("volume", {"direction": "up"}))


class SecondHearingTest(unittest.TestCase):
    def test_must_say_the_same(self):
        self.assertEqual(d("pause", st(YT), alt="Pause."), ("media", {"action": "pause"}))
        self.assertEqual(d("pause netflix", st(NF, SP), alt="pause"),
                         ("media", {"action": "pause", "app": "netflix"}))
        for text, alt in (("pause netflix", "pause spotify"), ("volume 40", "volume 50"),
                          ("skip 30 seconds", "skip 20 seconds")):
            self.assertIsNone(d(text, st(NF), alt=alt), (text, alt))
        # Words that ask for nothing don't count (2026-12-25; OneClearHearingTest).
        for alt in ("posture", "pours"):
            self.assertEqual(d("pause", st(NF), alt=alt), ("media", {"action": "pause"}), alt)
        self.assertIsNone(d("pause", st(NF), alt="How was the video?"))
        self.assertEqual(d("pause", st(YT), alt="   "), ("media", {"action": "pause"}))


class RepeatsAndButtonsTest(unittest.TestCase):
    """2026-11-21 misses: "Pause. Pause. Pause." (Claude ignored it), "Play. Hit play.",
    "Play the VLC media player.", Telegram's "Press next on youtube", "Set PC volume to
    24.", "increase volume to 60%"."""

    def test_said_again_in_one_breath(self):
        for text in ("Pause. Pause. Pause.", "pause pause pause", "Pause, pause.",
                     "pause pause the video", "Pause the video. Pause the video."):
            self.assertEqual(fastlane.parse(text).lane, "pause", text)
        self.assertEqual(fastlane.parse("play netflix play netflix").app, "netflix")
        self.assertEqual(fastlane.collapse("next next song"), "next song")
        self.assertEqual(fastlane.collapse(""), "")
        self.assertEqual(d("Pause. Pause. Pause.", st(YT)), ("media", {"action": "pause"}))

    def test_several_sentences_must_agree(self):
        r = fastlane.parse("Play. Hit play.")
        self.assertEqual((r.lane, r.app), ("play", None))
        r = fastlane.parse("Pause. Pause Netflix.")
        self.assertEqual((r.lane, r.app), ("pause", "netflix"))
        for text in ("Pause. Play.", "What happened? Pause video. Victory!",
                     "Pause Netflix. Pause Spotify.", "Pause. He said pause tomorrow."):
            self.assertIsNone(fastlane.parse(text), text)

    def test_the_button_by_name(self):
        cases = {"hit play": "play", "press play": "play", "press the pause button":
                 "pause", "click on the play button": "play", "tap next": "next",
                 "press next on youtube": "next", "hit the skip button": "next"}
        for text, lane in cases.items():
            self.assertEqual(fastlane.parse(text).lane, lane, text)
        self.assertEqual(fastlane.parse("press next on youtube").app, "youtube")
        for text in ("press it", "hit the road", "press enter", "click the link",
                     "hit play on that later maybe"):
            self.assertIsNone(fastlane.parse(text), text)

    def test_the_vlc_media_player(self):
        vlc = dict(exe="vlc.exe", title="Hannibal S01E03 - VLC media player", player=True)
        self.assertEqual(fastlane.parse("Play the VLC media player.").app, "vlc")
        self.assertEqual(d("Play the VLC media player.", st(off(SP), **vlc)),
                         ("media", {"action": "play", "app": "vlc"}))
        self.assertEqual(d("pause the vlc player", st(**vlc)),
                         ("media", {"action": "pause", "app": "vlc"}))

    def test_pc_volume(self):
        for text, level in (("Set PC volume to 24.", 24), ("Set PC volume to 55%.", 55),
                            ("set the computer volume to fifty", 50),
                            ("increase volume to 60%.", 60), ("lower the volume to 20", 20),
                            ("reduce the youtube volume to 30 percent", 30)):
            r = fastlane.parse(text)
            self.assertEqual((r.lane, r.direction, r.value), ("volume", "set", level), text)
        self.assertEqual(d("Set PC volume to 24.", st(SP)),
                         ("volume", {"direction": "set", "level": 24}))
        self.assertEqual(d("pc volume up", st()), ("volume", {"direction": "up"}))
        self.assertEqual(d("reduce the youtube volume to 30 percent", st(YT)),
                         ("volume", {"direction": "set", "level": 30, "app": "youtube"}))
        for text in ("increase volume to the max", "pc volume is too low",
                     "set pc volume to 150"):
            self.assertIsNone(fastlane.parse(text), text)


class TimingTest(unittest.TestCase):
    def test_timing_is_logged_and_kept(self):
        with self.assertLogs("jarvis", level=logging.INFO) as logs:
            d("pause", st(YT))
        self.assertTrue(any("fastlane:" in m and "decide" in m for m in logs.output))
        self.assertEqual(fastlane.LAST["lane"], "pause")
        self.assertEqual(fastlane.LAST["hit"], ["media", {"action": "pause"}])
        self.assertEqual(fastlane.LAST["snapshot_ms"], 1.0)
        self.assertLess(fastlane.LAST["decide_ms"], 50)
        d("pause", st(YT, SP))
        self.assertIsNone(fastlane.LAST["hit"])

    def test_decide_is_fast(self):
        import time
        s = st(YT, SP, off(NF), **YT_FRONT)
        t = time.perf_counter()
        for _ in range(200):
            d("skip 30 seconds on youtube", s)
            d("he said pause", s)
        self.assertLess((time.perf_counter() - t) / 400, 0.005)


class SessionSiteTest(unittest.TestCase):
    def test_by_the_window_that_shows_it(self):
        titles = ["SIDEMEN MAFIA IS BACK - YouTube - Brave", "Prime Video: The Boys - Brave",
                  "Panchayat S3 E1 - Watch on JioHotstar - Brave",
                  "Invincible Season 5 | Prime Video - YouTube - Brave"]
        site = fastlane.session_site
        self.assertEqual(site(Session("Brave", "Playing", "SIDEMEN MAFIA IS BACK"), titles),
                         "youtube")
        self.assertEqual(site(Session("Brave", "Playing", "The Boys"), titles), "prime")
        self.assertEqual(site(Session("Brave", "Playing", "Panchayat"), titles), "hotstar")
        self.assertEqual(site(Session("Brave", "Playing", "Invincible Season 5 | Prime Video"),
                              titles), "youtube")
        self.assertEqual(site(Session("Brave", "Paused", "Netflix"), []), "netflix")
        self.assertEqual(site(Session("Brave", "Paused", "Hidden tab"), titles), "browser")
        self.assertEqual(site(Session("Spotify.exe", "Playing", "You"), titles), "spotify")
        self.assertEqual(site(Session("VideoLAN.VLC", "Playing", "x"), titles), "vlc")


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        fastlane.enable({})

    def tearDown(self):
        fastlane.disable()

    def test_off_until_enabled(self):
        fastlane.disable()
        with mock.patch.object(media, "shared") as shared:
            self.assertIsNone(fastlane.snapshot())
        shared.assert_not_called()

    def test_built_from_the_modules(self):
        fake = mock.Mock()
        fake.sessions.return_value = [Session("Brave", "Playing", "The Boys"),
                                      Session("Spotify.exe", "Paused", "You")]
        user32 = mock.Mock()
        user32.GetForegroundWindow.return_value = 5
        wins = [(5, "brave.exe", "Prime Video: The Boys - Brave"), (9, "vlc.exe", "VLC")]
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(control, "user32", user32), \
                mock.patch.object(control, "_exe", return_value="brave.exe"), \
                mock.patch.object(control, "_title", return_value="Prime Video: The Boys - Brave"), \
                mock.patch.object(fastlane, "_top_windows", return_value=wins), \
                mock.patch.object(fastlane, "_front_url",
                                  return_value="primevideo.com/detail/0ABC") as url:
            s = fastlane.snapshot()
        url.assert_called_once_with(5)
        self.assertEqual([x.site for x in s.sessions], ["prime", "spotify"])
        self.assertEqual(s.front_site, "prime")
        self.assertTrue(s.player_open)
        self.assertTrue(s.sessions_ok)
        self.assertIsInstance(s.taken_ms, float)

    def test_unreadable_sessions_and_no_url_without_brave(self):
        fake = mock.Mock()
        fake.sessions.side_effect = RuntimeError("helper gone")
        user32 = mock.Mock()
        user32.GetForegroundWindow.return_value = 3
        with mock.patch.object(media, "shared", return_value=fake), \
                mock.patch.object(control, "user32", user32), \
                mock.patch.object(control, "_exe", return_value="spotify.exe"), \
                mock.patch.object(control, "_title", return_value="Spotify Premium"), \
                mock.patch.object(fastlane, "_top_windows", return_value=[]), \
                mock.patch.object(fastlane, "_front_url") as url:
            s = fastlane.snapshot()
        url.assert_not_called()
        self.assertFalse(s.sessions_ok)
        self.assertEqual(s.front_site, "spotify")


class FakeMS:
    def __init__(self, sessions, works=True):
        self._s = list(sessions)
        self.done = []
        self.works = works

    def sessions(self):
        return list(self._s)

    def act(self, cmd, s):
        self.done.append((cmd, s.title))
        now = {"pause": "Paused", "play": "Playing"}.get(cmd)      # Windows' list follows
        self._s = [replace(x, status=now) if now and x == s else x for x in self._s]
        return self.works

    def pause(self, ss):
        return sum(self.act("pause", s) for s in ss)


class PlanTest(unittest.TestCase):
    def setUp(self):
        fastlane.enable({})

    def tearDown(self):
        fastlane.disable()

    def test_only_its_own_name(self):
        self.assertIsNone(fastlane.plan("media", {"action": "pause"}))
        self.assertEqual(fastlane.ACTIONS, frozenset({"fast_media", "new_tab"}))
        with self.assertRaises(tools.ToolError):
            fastlane.plan("fast_media", {"app": "whatsapp", "action": "pause"})
        with self.assertRaises(tools.ToolError):
            fastlane.plan("fast_media", {"app": "prime", "action": "subtitles"})

    def test_keys_through_app_control(self):
        with mock.patch.object(control, "app_control", return_value=None) as ac:
            p = fastlane.plan("fast_media", {"app": "prime", "action": "forward",
                                             "value": 30})
            self.assertEqual(p.label, "Prime Video  ·  forward 30 s")
            self.assertIsNone(p.run())
        ac.assert_called_once_with("prime", "forward", 30)
        with mock.patch.object(control, "app_control",
                               side_effect=RuntimeError("The tab changed, so I stopped.")):
            p = fastlane.plan("fast_media", {"app": "hotstar", "action": "full_screen"})
            self.assertEqual(p.label, "JioHotstar  ·  full screen")
            self.assertEqual(p.run(), "The tab changed, so I stopped.")

    def run_session(self, sessions, args, titles=(), play_out=None, full_out=None):
        ms = FakeMS(sessions)
        wins = [(1, "brave.exe", t) for t in titles]
        with mock.patch.object(media, "shared", return_value=ms), \
                mock.patch.object(browser, "brave_tabs", return_value=[]), \
                mock.patch.object(fastlane, "_top_windows", return_value=wins), \
                mock.patch.object(browser, "play_session", return_value=play_out) as ps, \
                mock.patch.object(browser, "player_full_screen",
                                  return_value=full_out) as fs:
            p = fastlane.plan("fast_media", args)
            out = p.run()
        return p, out, ms, ps, fs

    def test_pause_exactly_that_session(self):
        boys = Session("Brave", "Playing", "The Boys")
        song = Session("Spotify.exe", "Playing", "You")
        p, out, ms, _, _ = self.run_session(
            [boys, song], {"app": "prime", "action": "pause", "title": "The Boys"},
            titles=["Prime Video: The Boys - Brave"])
        self.assertEqual(p.label, "Pause  ·  Prime Video")
        self.assertIsNone(out)
        self.assertEqual(ms.done, [("pause", "The Boys")])

    def test_pause_when_it_isnt_playing(self):
        _, out, ms, _, _ = self.run_session(
            [Session("Brave", "Paused", "The Boys")],
            {"app": "prime", "action": "pause"}, titles=["Prime Video: The Boys - Brave"])
        self.assertEqual(out, "Prime Video isn't playing.")
        self.assertEqual(ms.done, [])

    def test_play_shows_checks_and_goes_full_screen(self):
        _, out, ms, ps, fs = self.run_session(
            [Session("Brave", "Paused", "Panchayat")],
            {"app": "hotstar", "action": "play"},
            titles=["Panchayat - Watch on JioHotstar - Brave"])
        self.assertIsNone(out)
        ps.assert_called_once()
        fs.assert_called_once_with("hotstar")
        # It didn't start: no full screen, the message stays.
        _, out, _, _, fs = self.run_session(
            [Session("Brave", "Paused", "Panchayat")], {"app": "hotstar", "action": "play"},
            titles=["Panchayat - Watch on JioHotstar - Brave"],
            play_out="It didn't start. Press play there.")
        self.assertEqual(out, "It didn't start. Press play there.")
        fs.assert_not_called()

    def test_play_full_screen_can_be_turned_off(self):
        fastlane.enable({"full_screen_on_resume": False})
        _, out, _, _, fs = self.run_session(
            [Session("Brave", "Paused", "The Boys")], {"app": "prime", "action": "play"},
            titles=["Prime Video: The Boys - Brave"])
        fs.assert_not_called()


class OneClearHearingTest(unittest.TestCase):
    """25 Dec 2026: one clear hearing, one garbled. The clear request stands, unless the
    other hearing asks for something itself."""
    PAUSE = ("media", {"action": "pause"})

    def setUp(self):
        fastlane.enable({})

    def check(self, state, cases):
        for text, alt, want in cases:
            with self.subTest(text=text, alt=alt):
                self.assertEqual(d(text, state, alt), want)

    def test_what_plays(self):
        level = ("volume", {"direction": "set", "level": 45})
        self.check(st(NF, **NF_FRONT), [
            ("Pause Netflix.", "How was Netflix?", self.PAUSE),
            ("Boss!", "Pause", self.PAUSE),
            ("What a goal! Pause the video.", "Pause the video.", self.PAUSE),
            ("Uh, pause the video.", "Pause the video.", self.PAUSE),
            ("Set volume to 45.", "Sat volume at forty five", level),
            ("Pause.", "Don't pause it.", None), ("Pause.", "Close it.", None),
            ("Pause.", "Pause and remember the milk.", None),
            ("Pause Netflix.", "Close Netflix.", None),
            ("Pause Netflix.", "Pause Spotify.", None),
            ("Great boss!", "Pause", None), ("Close", "Pause", None),
            ("Open Brave. Pause the video.", "Pause the video.", None),
            # A volume misheard is loud: both must say the number.
            ("Set volume to 45.", "Set volume to 54.", None),
            ("Set volume to 45.", "Sad volume today.", None)])

    def test_play_must_sound_like_play(self):
        play = ("media", {"action": "play"})
        self.check(st(off(NF), **NF_FRONT), [
            ("Play Netflix.", "Play Netflicks.", play),
            ("Play Netflix.", "in our streets.", None), ("Play Netflix.", "No.", None),
            ("Play Netflix.", "Cancel Netflix.", None), ("Play Netflix.", "I hate Netflix", None),
            ("Play music.", "No music.", None), ("Play Spotify.", "Baby is sleeping.", None),
            # A bare "play" is never taken from one hearing.
            ("Play.", "Lee.", None), ("Play.", "Later.", None), ("Play.", "Hey.", None),
            ("Play.", "Play it cool man", None),
            ("Play Netflix.", "Don't play Netflix.", None)])

    def test_the_review_of_25_december(self):
        """Pairs that acted though the other hearing said no, asked, or meant another thing."""
        yes = ("app_control", {"app": "netflix", "action": "next_episode"})
        self.check(st(NF, **NF_FRONT), [
            ("Set volume to 80.", "Set brightness to 80.", None),
            ("Set volume to 80.", "My grandma is 80.", None),
            ("Turn it up.", "Turn it off.", None),
            ("Next.", "Nest", yes), ("Next.", "No, wait.", None), ("Next.", "No.", None),
            ("Next.", "What's next?", None), ("Next.", "Baby is sleeping.", None),
            ("Next song.", "What's the next song?", None),
            ("Next song.", "I love the next song", None),
            ("Pause Netflix.", "Should I pause Netflix?", None),
            ("Pause.", "Was he there?", None),
            ("Skip this.", "Unskip this", None), ("Mute.", "It's raining.", None)])

    def test_a_request_followed_by_talk(self):
        """Heard the same twice: only words said to Jarvis may follow the request."""
        for text, want in (("Next. That is what she wanted.", False),
                           ("Pause the video. She said it is late.", False),
                           ("Wait. Pause the video.", False),
                           ("Pause the video. Thanks, Jarvis.", True),
                           ("What a goal! Pause the video.", True)):
            with self.subTest(text=text):
                self.assertEqual(d(text, st(NF, **NF_FRONT), text), self.PAUSE if want else None)

    def test_play_spotify_when_it_is_closed(self):
        self.assertEqual(d("Play Spotify.", st()), ("spotify_resume", {}))


if __name__ == "__main__":
    unittest.main()
