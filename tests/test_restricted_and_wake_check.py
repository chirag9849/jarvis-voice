"""Design note: two "close the current tab on Brave" commands just vanished.
They were unsure wakes (only his trained wake model fired; the stock one scores his voice
0.01-0.1), and screen tasks never run after one. Now local Whisper and ElevenLabs
hear the clip that woke Jarvis: "Hey Jarvis" in it makes the wake sure. A request
that's still dropped says so, and a refused (hard-tier) request shows the red
"Restricted" box with a short shake.
Nothing here reaches the network, the screen or the owner's data."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import agent, island, listener, overlay
from jarvis import app as app_mod
from jarvis.listener import Listener, is_soft_wake, wake_heard_ok
from test_island import OverlayStateTest, setUpModule, tearDownModule  # noqa: F401


class FakeScribe:
    def __init__(self, text="Hey, Jarvis.", error=None, gate=None):
        self.text, self.error, self.gate = text, error, gate
        self.calls = []

    def transcribe(self, audio, keyterms=(), command=None, language=None):
        self.calls.append((len(audio), tuple(keyterms), language))
        if self.gate is not None:
            self.gate.wait(5)
        if self.error:
            raise self.error
        return self.text


class FakeWhisper:
    def __init__(self, text="Hey Jarvis", ready=True, error=None):
        self.text, self.ready, self.error = text, ready, error
        self.calls = []

    def transcribe(self, audio, timeout=None, language=None):
        self.calls.append((len(audio), language))
        if self.error:
            raise self.error
        return self.text


CLIP = int(16000 * 1.6)


def bare_listener(scribe=None, whisper=None, unsure=True, pause_only=False, dry_run=False,
                  taken=None):
    lis = Listener.__new__(Listener)
    lis._unsure, lis._pause_only = unsure, pause_only
    lis._app = SimpleNamespace(scribe=scribe, whisper=whisper, dry_run=dry_run)
    lis._wake_clip = np.zeros(CLIP, np.float32)
    lis.pc_sound = SimpleNamespace(mic_taken=lambda: taken)
    return lis


def settle(lis, wait_s=2.0):
    meta = {"unsure": lis._unsure, "stock": 0.05, "personal": 0.99}
    Listener._settle_wake(meta, lis._wake_check, wait_s=wait_s)
    return meta


class WakeHeardRuleTest(unittest.TestCase):
    # What the two hearings wrote for today's real wake clips and his everyday talk
    # (2026-11-18 03:40, scratchpad wake_clip_variants.py).
    def test_measured_hearings(self):
        yes = [("scribe", "Hey, Jarvis."), ("scribe", "Jarvis."),
               ("scribe", "Hey, Jarvis, shut down."), ("whisper", "Hey Jarvis"),
               ("whisper", "Hey, Jarvis."),
               ("scribe", "\u0939\u0947 \u091c\u093e\u0930\u094d\u0935\u093f\u0938")]
        no = [("scribe", "Jarvis, even stars need"), ("scribe", "Open the windows to Jarvis."),
              ("scribe", "Hey Travis"), ("scribe", "Hey, Janice."), ("scribe", ""),
              ("whisper", "Hey, Jailfish, shut down."), ("whisper", "you know"),
              ("whisper", "Did you see where Pratt is?")]
        for src, text in yes:
            self.assertTrue(wake_heard_ok(src, text), (src, text))
        for src, text in no:
            self.assertFalse(wake_heard_ok(src, text), (src, text))


class WakeCheckTest(unittest.TestCase):
    def test_either_hearing_saying_hey_jarvis_makes_it_sure(self):
        for sc, wh, by in ((FakeScribe("Hey, Jarvis."), FakeWhisper("you know"), "scribe"),
                           (FakeScribe(error=RuntimeError("HTTP 500")),
                            FakeWhisper("Hey, Jarvis."), "whisper"),
                           (FakeScribe("Jarvis."), None, "scribe"),
                           (None, FakeWhisper("Hey Jarvis"), "whisper")):
            lis = bare_listener(sc, wh)
            lis._check_wake()
            meta = settle(lis)
            self.assertFalse(meta["unsure"], by)
            self.assertTrue(meta["wake_heard"].startswith(by + ": "), meta["wake_heard"])
        # Whisper's yes: ElevenLabs isn't asked at all (design note, rule 58).
        sc, wh = FakeScribe(), FakeWhisper()
        lis = bare_listener(sc, wh)
        lis._check_wake()
        settle(lis)
        self.assertEqual(sc.calls, [])
        self.assertEqual(wh.calls, [(CLIP, None)])
        # Whisper's "maybe": ElevenLabs in English with the "Jarvis" hint, whole clip.
        sc, wh = FakeScribe(), FakeWhisper("There's our business.")
        lis = bare_listener(sc, wh)
        lis._check_wake()
        settle(lis)
        self.assertEqual(sc.calls, [(CLIP, ("Jarvis",), "en")])

    def test_whisper_says_no_so_elevenlabs_is_not_paid(self):
        sc, wh = FakeScribe(), FakeWhisper("Open the window, it's too hot in here.")
        lis = bare_listener(sc, wh)
        lis._check_wake()
        meta = settle(lis)
        self.assertEqual(sc.calls, [])
        self.assertTrue(meta["unsure"])
        self.assertTrue(meta.get("not_jarvis"))

    def test_talk_or_failures_stay_unsure(self):
        for sc, wh in ((FakeScribe("Open the windows to Jarvis."),
                        FakeWhisper("Open the window.")),
                       (FakeScribe(error=RuntimeError("HTTP 500")),
                        FakeWhisper(error=RuntimeError("off"))),
                       (FakeScribe("Hey, Janice."), FakeWhisper(ready=False))):
            lis = bare_listener(sc, wh)
            lis._check_wake()
            meta = settle(lis)
            self.assertTrue(meta["unsure"])
            self.assertIn("scribe: ", meta["wake_heard"])

    def test_the_first_yes_ends_the_wait_and_a_slow_no_isnt_waited_for(self):
        gate = threading.Event()
        lis = bare_listener(FakeScribe("Hey, Jarvis.", gate=gate), FakeWhisper("Hey Jarvis"))
        lis._check_wake()
        t = time.monotonic()
        self.assertFalse(settle(lis)["unsure"])            # Whisper's yes, Scribe still out
        self.assertLess(time.monotonic() - t, 1.0)
        lis = bare_listener(FakeScribe("Hey, Jarvis.", gate=gate), None)
        lis._check_wake()
        t = time.monotonic()
        meta = settle(lis, wait_s=0.05)
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertEqual((meta["unsure"], meta["wake_heard"]), (True, "no answer in time"))
        gate.set()

    def test_no_check_when_it_isnt_needed_or_allowed(self):
        cases = (dict(unsure=False), dict(pause_only=True), dict(dry_run=True),
                 dict(taken="Wispr Flow"))
        for kw in cases:
            sc, wh = FakeScribe(), FakeWhisper()
            lis = bare_listener(sc, wh, **kw)
            lis._check_wake()
            self.assertIsNone(lis._wake_check, kw)
            self.assertEqual((sc.calls, wh.calls), ([], []), kw)
        lis = bare_listener(None, FakeWhisper(ready=False))
        lis._check_wake()
        self.assertIsNone(lis._wake_check)
        meta = {"unsure": True}
        Listener._settle_wake(meta, None)
        self.assertEqual(meta, {"unsure": True})          # no check: unchanged


class UnsureScreenNoteTest(unittest.TestCase):
    def test_a_dropped_screen_task_says_why(self):
        from test_screen_tiers import make_app
        a, mod = make_app(("screen_task", {"goal": "close this tab"}))
        entry = {}
        a._decide_and_act("close this tab", 0, None, entry, {"strong": True, "unsure": True})
        self.assertEqual(entry["outcome"], "ignored (unsure wake: no screen task)")
        a._flash.assert_called_once_with(mod.Jarvis.UNSURE_SCREEN_NOTE, error=True)

    def test_a_sure_wake_keeps_the_screen_task(self):
        # Once the wake check heard "Jarvis", the screen task goes on (to the easier
        # tier's "allowed, allowed" question; test_screen_tiers covers that part).
        from test_screen_tiers import make_app
        a, mod = make_app(("screen_task", {"goal": "close the current tab", "app": "brave"}))
        a._resume_after = mock.Mock(return_value=False)
        a._run_plan = mock.Mock(return_value=None)
        entry = {}
        with mock.patch.object(mod.time, "sleep"):
            a._decide_and_act("close the current tab on Brave", 0, None, entry,
                              {"strong": True, "unsure": False})
        self.assertEqual(entry["tool"], "screen_task")
        self.assertNotIn("unsure_drop", entry)
        self.assertNotIn(mock.call(mod.Jarvis.UNSURE_SCREEN_NOTE, error=True),
                         a._flash.call_args_list)


class FlashTest(unittest.TestCase):
    def make(self):
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.overlay = mock.Mock()
        a.listener = None
        a._cmd_gen, a._gen = None, 0
        return a

    def test_the_hard_tier_refusal_is_restricted(self):
        a = self.make()
        with mock.patch.object(app_mod.time, "sleep") as sleep:
            a._flash(agent.HARD_MSG)
        a.overlay.restricted.assert_called_once_with(agent.HARD_MSG)
        a.overlay.message.assert_not_called()
        # Long enough to read its 29 words (2026-12-25: it went after 3.5 s).
        sleep.assert_called_once_with(len(agent.HARD_MSG.split()) / 3.0)

    def test_other_messages_are_not(self):
        a = self.make()
        with mock.patch.object(app_mod.time, "sleep"):
            a._flash("Stopped.")
            a._flash("Couldn't find it.", error=True)
        a.overlay.restricted.assert_not_called()
        self.assertEqual(a.overlay.message.call_count, 2)

    def test_a_model_no_to_a_hard_request_is_restricted(self):
        from test_screen_tiers import make_app
        a, mod = make_app(("answer", {"text": "I can't shut down the PC."}))
        a._decide_and_act("shut down the computer", 0, None, {}, {"strong": True})
        self.assertEqual(a._flash.call_args.kwargs.get("restricted"), True)
        a, mod = make_app(("answer", {"text": "It's 3 PM."}))
        a._decide_and_act("what time is it", 0, None, {}, {"strong": True})
        self.assertIsNone(a._flash.call_args.kwargs.get("restricted"))


class RestrictedBoxTest(OverlayStateTest):
    def test_red_shake_then_any_other_message_is_normal(self):
        ov = self.ov
        ov.restricted(agent.HARD_MSG)
        self.pump()
        self.assertEqual((ov.st.status, ov.st.error, ov.st.restricted),
                         ("Restricted", True, True))
        ov._shake_at = -10.0                       # shake over: centred
        ov._render()
        (w, _), x_still, _ = self.frames[-1]
        ov._shake_at = time.monotonic() - 0.028    # a quarter of a swing in
        ov._render()
        (w2, _), x_shaken, _ = self.frames[-1]
        self.assertEqual(w, w2)
        self.assertGreaterEqual(abs(x_shaken - x_still), 5)
        ov.message("Stopped.")
        self.pump(5)
        self.assertFalse(ov.st.restricted)

    def test_shake_dx(self):
        self.assertEqual(overlay.shake_dx(-0.1), 0)
        self.assertEqual(overlay.shake_dx(overlay.SHAKE_S), 0)
        self.assertEqual(overlay.shake_dx(5.0), 0)
        dx = [overlay.shake_dx(i / 200, 1.25) for i in range(100)]
        self.assertTrue(any(d > 0 for d in dx) and any(d < 0 for d in dx))
        self.assertLessEqual(max(abs(d) for d in dx), round(overlay.SHAKE_PX * 1.25))


class RedTest(unittest.TestCase):
    def test_restricted_is_red_in_both_themes(self):
        self.assertIs(island._warn(island.State(error=True, restricted=True)), island.RED)
        self.assertIs(island._warn(island.State(error=True)), island.WARN)
        self.assertEqual(island._sui_warn(island.State(restricted=True)), island.SUI_RED_RGB)
        for theme in island.THEME_NAMES:
            isl = island.Island(1.0, theme=theme) if "theme" in \
                island.Island.__init__.__code__.co_varnames else island.Island(1.0)
            st = island.State(mode="message", status="Restricted", text=agent.HARD_MSG,
                              error=True, restricted=True)
            lay = isl.layout(st)
            img = isl.frame(st, lay.w, lay.h, t=1.0, lay=lay)
            self.assertEqual(img.mode, "RGBA")


# ---- 2026-11-18 03:55: like asks first, the screen fallback's goal, Spotify, spend ----------
class LikeAsksFirstTest(unittest.TestCase):
    def test_like_this_video_becomes_a_screen_task(self):
        from jarvis import brain
        for app in ("youtube", "spotify", ""):
            tool, args = brain.sanity_check("like this video", "app_control",
                                            {"app": app, "action": "like"})
            self.assertEqual(tool, "screen_task", app)
            self.assertEqual(agent.easy_request(args["goal"]), "account")


class ScreenGoalTest(unittest.TestCase):
    def test_his_words_unless_they_miss_the_decided_name(self):
        from jarvis.tools import Tools
        g = Tools._screen_goal
        self.assertEqual(g("Turn on the case on Spotify.", "spotify_play",
                           {"query": "Kesariya", "kind": "track"}), "play Kesariya on Spotify")
        self.assertEqual(g("play kesariya on spotify please", "spotify_play",
                           {"query": "Kesariya"}), "play kesariya on spotify please")
        self.assertEqual(g("turn on captions and make it full screen", "app_control",
                           {"app": "youtube", "action": "captions"}),
                         "turn on captions and make it full screen")
        self.assertEqual(g(None, "spotify_play", {"query": "Kesariya"}),
                         "play Kesariya on Spotify")


class FakeCtrl:
    def __init__(self, kind, name="", children=()):
        self.ControlTypeName, self.Name, self._kids = kind, name, list(children)

    def GetChildren(self):
        return list(self._kids)


def spotify_window(doc_name, results):
    player = FakeCtrl("GroupControl", "Now playing bar",
                      [FakeCtrl("ButtonControl", "Play")])
    library = FakeCtrl("DataGridControl", "Your Library",
                       [FakeCtrl("ButtonControl", "Play Kesariya Mix")])
    doc = FakeCtrl("DocumentControl", doc_name, [library, player] + results)
    return FakeCtrl("WindowControl", "Spotify Premium", [doc])


class SpotifySearchPageTest(unittest.TestCase):
    def test_top_result_card_and_song_rows(self):
        from jarvis import spotify
        card = FakeCtrl("GroupControl", "Top result", [
            FakeCtrl("GroupControl", "Kesariya (From Brahmastra)",
                     [FakeCtrl("ButtonControl", "Play")])])
        songs = FakeCtrl("GroupControl", "Songs", [
            FakeCtrl("ButtonControl", "Play Kesariya Rangu")])
        win = spotify_window("Search for Kesariya | Spotify", [card, songs])
        button, label = spotify._search_play(win, "Kesariya")
        self.assertEqual((button.Name, label), ("Play", "Kesariya (From Brahmastra)"))
        win = spotify_window("Search for Kesariya | Spotify", [songs])
        button, label = spotify._search_play(win, "Kesariya by Arijit")
        self.assertEqual(label, "Kesariya Rangu")

    def test_never_the_player_bar_the_library_or_an_old_search(self):
        from jarvis import spotify
        win = spotify_window("Search for Kesariya | Spotify", [])
        self.assertEqual(spotify._search_play(win, "Kesariya"), (None, ""))
        old = spotify_window("Search for Tum Hi Ho | Spotify",
                             [FakeCtrl("ButtonControl", "Play Tum Hi Ho")])
        self.assertEqual(spotify._search_play(old, "Kesariya"), (None, ""))
        other = spotify_window("Search for Kesariya | Spotify",
                               [FakeCtrl("ButtonControl", "Play Chaleya")])
        self.assertEqual(spotify._search_play(other, "Kesariya"), (None, ""))


class SpendInRupeesTest(unittest.TestCase):
    def summary(self):
        return {"api": None, "words": "today", "usd": 0.0523, "first": 0.0, "start": 0.0,
                "el_month_s": 0.0, "el_month_live_s": 600.0,
                "apis": {"anthropic": {"usd": 0.05, "calls": 41, "units": {},
                                       "models": {"claude-haiku-5-5": 0.04,
                                                  "claude-sonnet-5-5": 0.01}},
                         "elevenlabs": {"usd": 0.0023, "calls": 25,
                                        "units": {"seconds": 372.0}, "models": {}}}}

    def test_rupees_only(self):
        from jarvis import spend
        text = spend.format_report(self.summary(), credit_left=98.5, rate=88.0,
                                   currency="inr")
        self.assertNotIn("$", text)
        self.assertIn("Spent today: about Rs 4.6.", text)
        self.assertIn("Claude: Rs 4.4, 41 calls.", text)
        self.assertIn("6.2 min of audio", text)
        self.assertIn("Claude credit left: about Rs 8,668.", text)
        both = spend.format_report(self.summary(), credit_left=98.5, rate=88.0)
        self.assertIn("$", both)                          # the script keeps dollars

    def test_the_spoken_phrase_uses_rupees(self):
        from jarvis import spend
        with mock.patch.object(spend, "report", return_value="x") as rep:
            spend.plan("spend", {"period": "today"}).run()
        self.assertEqual(rep.call_args.kwargs.get("currency"), "inr")


class FullMessageTest(OverlayStateTest):
    def test_every_line_shown_and_its_breaks_kept(self):
        lines = [f"Line number {i} of the spend answer, long enough to wrap." for i in range(5)]
        self.ov.message("\n".join(lines), full=True)
        self.pump()
        self.assertTrue(self.ov.st.full)
        lay = self.ov.island.layout(self.ov.st)
        self.assertGreaterEqual(len(lay.lines), 5)
        self.assertFalse(any(x.endswith("…") for x in lay.lines))
        self.ov.message("Stopped.")
        self.pump(5)
        self.assertFalse(self.ov.st.full)

    def test_flash_full_holds_long_enough(self):
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.overlay, a.listener, a._cmd_gen, a._gen = mock.Mock(), None, None, 0
        text = " ".join(["word"] * 40)
        with mock.patch.object(app_mod.time, "sleep") as sleep:
            a._flash(text, reading=True, full=True)
        a.overlay.message.assert_called_once_with(text, status="Jarvis", error=False,
                                                  full=True)
        self.assertEqual(sleep.call_args.args[0], 16.0)


class WakeGateTest(unittest.TestCase):
    """2026-11-18 11:14: talk ("Happy New Year", "This is happening because") and a song's
    "Yeah. Yeah." opened the box as wakes; the check had heard no "Jarvis" each time."""
    def gated(self, box, done=True, held=True):
        lis = Listener.__new__(Listener)
        lis._unsure, lis._pause_only, lis._follow = True, False, False
        lis._box_held, lis._no_box = held, held
        lis._wake_meta = {"unsure": True}
        ev = threading.Event()
        if done:
            ev.set()
        lis._wake_check = (ev, dict(box))
        lis.overlay, lis.learner = mock.Mock(), mock.Mock()
        lis._close_live, lis._reset_wake, lis._ended_later = mock.Mock(), mock.Mock(), mock.Mock()
        lis._ring = mock.Mock()
        lis.state = "listening"
        return lis

    def test_a_yes_shows_the_box(self):
        lis = self.gated({"ok": "scribe: Hey, Jarvis.", "scribe": "Hey, Jarvis."})
        self.assertEqual(lis._wake_gate(mock.Mock()), "sure")
        self.assertFalse(lis._unsure)
        self.assertFalse(lis._wake_meta["unsure"])
        lis.overlay.listening.assert_called_once_with(None)
        self.assertEqual(lis.state, "listening")

    def test_a_clear_no_drops_it_quietly(self):
        for heard in ({"whisper": "Happy New Year.", "scribe": "Ah, but no, either."},
                      {"whisper": "Yeah.", "scribe": "Yeah. Yeah."},
                      {"whisper": "This is happening because", "scribe_error": "x: y"}):
            lis = self.gated(heard)
            self.assertEqual(lis._wake_gate(mock.Mock()), "drop", heard)
            self.assertEqual(lis.state, "idle")
            lis.learner.outcome.assert_called_once_with("neg?")
            lis._ended_later.assert_called_once()
            self.assertFalse(lis._ended_later.call_args.kwargs.get("said_nothing", True))
            lis.overlay.hide.assert_not_called()          # the box never showed
            lis.overlay.listening.assert_not_called()

    def test_failures_or_a_running_check_never_drop(self):
        lis = self.gated({"whisper_error": "WhisperOff: game", "scribe_error": "net"})
        self.assertEqual(lis._wake_gate(mock.Mock()), "")
        self.assertIsNone(lis._wake_check)                  # stays unsure, as before
        self.assertEqual(lis.state, "listening")
        lis = self.gated({"whisper": "Yeah."}, done=False)  # Scribe still out
        self.assertEqual(lis._wake_gate(mock.Mock()), "")
        self.assertEqual(lis.state, "listening")

    # His "Hey Jarvis" at 0.990, heard as "Hey, John." while ElevenLabs couldn't be reached.
    DOWN = {"whisper": "Hey, John.", "scribe_error": "ScribeError: couldn't connect"}
    MUSIC = {"unsure": True, "needs_yes": True, "personal": 0.990, "echo": "unknown",
             "pc_playing": True, "room": "voice"}

    def test_a_near_sound_with_the_cloud_down_stays_unsure(self):
        lis = self.gated(self.DOWN)
        lis._wake_meta = dict(self.MUSIC)
        with self.assertLogs("jarvis", "INFO") as logs:
            self.assertEqual(lis._wake_gate(mock.Mock()), "")
        self.assertIn("couldn't connect", logs.output[0])
        self.assertEqual(lis.state, "listening")
        self.assertTrue(lis._unsure and lis._wake_meta["unsure"])
        self.assertIsNone(listener.wake_drop_reason(lis._wake_meta))      # his words may run
        # The words ended before the check did: the same.
        ev, meta = threading.Event(), dict(self.MUSIC)
        ev.set()
        Listener._settle_wake(meta, (ev, dict(self.DOWN)), wait_s=0.01)
        self.assertTrue(meta["unsure"])
        self.assertIsNone(listener.wake_drop_reason(meta))

    def test_everything_else_with_the_cloud_down_stays_a_no(self):
        for box, meta in ((dict(self.DOWN, whisper="Hey guys, it's"), self.MUSIC),
                          (dict(self.DOWN, whisper="This is happening because"), self.MUSIC),
                          (dict(self.DOWN, whisper="John is here."), self.MUSIC),
                          ({"whisper": "Hey, John.", "scribe": "Hey, John."}, self.MUSIC),
                          (self.DOWN, dict(self.MUSIC, personal=0.8)),
                          (self.DOWN, dict(self.MUSIC, echo="echo")),
                          # A video's own line: "Hey, Jack." / "Close the tab." ran.
                          (dict(self.DOWN, whisper="Hey, Jack."), dict(self.MUSIC, room="pc")),
                          (self.DOWN, dict(self.MUSIC, room="unsure")),
                          (self.DOWN, dict(self.MUSIC, room=None))):
            lis = self.gated(box)
            lis._wake_meta = dict(meta)
            self.assertEqual(lis._wake_gate(mock.Mock()), "drop", (box, meta))
            ev, meta = threading.Event(), dict(meta)
            ev.set()
            Listener._settle_wake(meta, (ev, dict(box)), wait_s=0.01)
            self.assertIsNotNone(listener.wake_drop_reason(meta), box)

    def test_settle_marks_a_clear_no(self):
        ev = threading.Event()
        ev.set()
        meta = {"unsure": True}
        Listener._settle_wake(meta, (ev, {"whisper": "Yeah.", "scribe": "Yeah. Yeah.",
                                          "left": 0}), wait_s=0.01)
        self.assertTrue(meta.get("not_jarvis"))
        meta = {"unsure": True}
        Listener._settle_wake(meta, (ev, {"scribe_error": "net", "left": 0}), wait_s=0.01)
        self.assertFalse(meta.get("not_jarvis"))


class SecondLookTest(unittest.TestCase):
    """25 Dec 2026: his model fires before "Jarvis" is over, the stock one 80-240 ms later. An
    unsure wake's box then comes at once; the check still decides if anything runs."""
    def look(self, scores, box=None):
        lis = WakeGateTest.gated(self, box or {}, done=box is not None)
        lis._wake_check[1].update(box or {})
        lis._look, lis.wake = 3, mock.Mock()
        for s in scores:
            if lis._look:                        # as _listen_step does
                lis._second_look(s)
        return lis

    def test_the_stock_model_shows_the_box_and_nothing_else(self):
        lis = self.look([0.2, 0.6, 0.8])
        lis.overlay.listening.assert_called_once_with(None)
        self.assertFalse(lis._no_box)
        self.assertTrue(lis._unsure and lis._wake_meta["unsure"])     # still unsure
        lis.wake.reset.assert_called_once()

    def test_a_no_after_it_still_drops_and_hides_the_box(self):
        lis = self.look([0.6], {"whisper": "Yeah.", "scribe": "Yeah."})
        self.assertEqual(lis._wake_gate(mock.Mock()), "drop")
        lis.overlay.hide.assert_called_once()

    def test_a_yes_after_it_draws_no_second_box(self):
        lis = self.look([0.6], {"ok": "whisper: Hey Jarvis."})
        self.assertEqual(lis._wake_gate(mock.Mock()), "sure")
        lis.overlay.listening.assert_called_once()

    def test_not_under_the_level_nor_after_240_ms(self):
        for scores in ([0.4, 0.49, 0.49], [0.1, 0.1, 0.1, 0.9]):
            lis = self.look(scores)
            lis.overlay.listening.assert_not_called()
            lis.wake.reset.assert_called_once()

    def test_only_with_the_pc_silent_and_a_voice_in_the_room(self):
        from tests.test_wake_while_playing import make, step
        def looks(mine, stock, verdict="voice", **kw):
            lis = make(mine, stock, **kw)
            lis.echo.judge = lambda: (verdict, 1.0)
            step(lis)
            return lis._look
        silent = {"playing": False, "media": False}
        self.assertEqual(looks(0.99, 0.04, **silent), 3)
        self.assertEqual(looks(0.99, 0.04), 0)                         # a video plays
        self.assertEqual(looks(0.99, 0.04, media=False), 0)            # any other sound
        for verdict in ("unknown", "echo"):
            self.assertEqual(looks(0.99, 0.04, verdict, **silent), 0)
        self.assertEqual(looks(0.0, 0.32, **silent), 0)                # soft: the stock one alone
        self.assertEqual(looks(0.99, 0.2, **silent), 0)                # sure already


class SoftWakeTest(unittest.TestCase):
    """2026-11-18 11:21: talk woke Jarvis on the stock model alone (0.31, his model 0.006),
    a sure wake, so it skipped the check. Measured on today's wake clips: real ones there
    (stock 0.32-0.50) all started "Hey" in Whisper's hearing, the talk ones didn't."""
    def test_which_wakes_are_soft(self):
        self.assertTrue(is_soft_wake(0.314, 0.006, True, False))      # 11:21:07, talk
        self.assertTrue(is_soft_wake(0.366, 0.0, True, False))        # 10:50:27, talk
        self.assertFalse(is_soft_wake(0.587, 0.018, True, False))     # stock sure enough
        self.assertFalse(is_soft_wake(0.377, 0.838, True, False))     # both models fired
        self.assertFalse(is_soft_wake(0.04, 0.98, False, True))       # unsure, not soft
        self.assertFalse(is_soft_wake(0.31, 0.0, True, False, personal_on=False))

    def test_loose_rule_takes_a_hey_from_whisper_only(self):
        for text in ("Hey, Jairus.", "Hey, Chivvies!", "Hey, jobless.", "Hey Jarvis!"):
            self.assertTrue(wake_heard_ok("whisper", text, loose=True), text)
        for text in ("and it's going to be lost, and you're going to be", "Gucci Giants!",
                     "This is happening because", ""):
            self.assertFalse(wake_heard_ok("whisper", text, loose=True), text)
        self.assertFalse(wake_heard_ok("whisper", "Hey, Jairus."))           # strict
        self.assertFalse(wake_heard_ok("scribe", "Hey, Jairus.", loose=True))

    def test_a_soft_wake_is_checked_loosely(self):
        lis = bare_listener(FakeScribe("Hey, Charvis."), FakeWhisper("Hey, Chivvies!"))
        lis._soft = True
        lis._check_wake()
        self.assertFalse(settle(lis)["unsure"])
        lis = bare_listener(FakeScribe("Gucci Giants."), FakeWhisper("Gucci Giants!"))
        lis._soft = True
        lis._check_wake()
        meta = settle(lis)
        self.assertTrue(meta["unsure"] and meta.get("not_jarvis"))
        lis = bare_listener(FakeScribe("Hey, Charvis."), FakeWhisper("Hey, Chivvies!"))
        lis._check_wake()                                   # an unsure wake: strict
        self.assertTrue(settle(lis)["unsure"])


if __name__ == "__main__":
    unittest.main()
