"""Work before the final words (jarvis.early): never twice, never on words that may still
change, undone when the final words differ, Claude's early answer used only for the very same
words. No model, media, window or volume here."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import control, early, fastlane, media, realtime, timing, tools
from jarvis.tools import Plan
from test_rewake import real_app

ALL = realtime.Way({"prepare", "ask_early", "act_early"})


class Player:
    """One media session, and everything done to it."""

    def __init__(self, status="Playing"):
        self.status, self.did = status, []
        self.raw = SimpleNamespace(label=lambda: "Player")

    def pause(self, targets):
        self.did.append("pause")
        self.status = "Paused"
        return 1

    def resume(self, targets):
        self.did.append("resume")
        self.status = "Playing"
        return 1

    def state(self):
        return fastlane.State(sessions=(fastlane.Item(
            "app", self.status, "t", "youtube", raw=self.raw),))


class Brain:
    client = None
    last_source = "claude"

    def __init__(self, delay=0.0):
        self.early, self.late, self.delay = [], [], delay
        self.answer = ("open_app", {"name": "x"})

    def prepare(self, text, memory, **kw):
        self.early.append(text)
        timing.brain_marks()("asked")
        time.sleep(self.delay)
        return self.answer, 0.0003

    def decide(self, text, memory, **kw):
        self.late.append(text)
        return self.answer


class Base(unittest.TestCase):
    way = ALL

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.player, self.volume = Player(), [0.30]
        self.brain = Brain()
        a = self.app = real_app()
        a.brain, a.lane = self.brain, None
        a.hooks = None
        a.tools = SimpleNamespace(plan=self.plan, heard=None, screen_allowed=True,
                                  agent_report=None)
        a._extras_on = lambda: True
        ready = threading.Event()
        ready.set()
        a.prefetch_context = lambda: setattr(a, "_ctx", {"done": ready, "text": None})
        a.prefetch_context()
        a.listener = SimpleNamespace(_no_box=True, learner=None)
        a._linger = lambda *x: None
        a.credit_check = False
        a._resume_after = lambda *x: False
        a._feed_second_brain = lambda *x: None
        a._learn_names = lambda *x, **k: None
        self.ran = []
        fastlane.enable({})
        for t in (mock.patch.object(fastlane, "snapshot", lambda *x, **k: self.player.state()),
                  mock.patch.object(media, "shared", lambda: self.player),
                  mock.patch.object(tools, "system_volume", self.system_volume),
                  mock.patch("jarvis.extras.match", lambda *x, **k: None),
                  mock.patch("jarvis.extras.plan", lambda *x, **k: None),
                  mock.patch("jarvis.extras.answer_pending", lambda *x, **k: None)):
            t.start()
            self.addCleanup(t.stop)
        self.addCleanup(setattr, fastlane, "_ON", False)

    def system_volume(self, level=None):
        was = self.volume[0]
        if level is not None:
            self.volume[0] = level
        return was

    def plan(self, name, args=None):
        def run():
            self.ran.append((name, dict(args or {})))
            if name == "volume":
                step = {"up": 0.1, "down": -0.1}.get(args["direction"])
                self.volume[0] = args["level"] / 100 if step is None else \
                    self.volume[0] + step
            if name in ("media", "fast_media"):
                self.player.did.append("late " + args["action"])
        return Plan(name, run)

    def begin(self, live="", way=None):
        self.live = SimpleNamespace(partial=live, text="", done=False, skipped="")
        e = early.Early(self.app, way or self.way, early.Waste(self.dir / "w.json"),
                        times=timing.Times())
        e._whisper = lambda job, audio: self.local
        return e

    def pause_for_breath(self, e, live, local, partial=None):
        """He goes quiet with this heard so far; wait for the early work."""
        self.live.partial, self.local = live, local
        before = set(threading.enumerate())
        e.quiet(lambda: [0.0], local if partial is None else partial, self.live)
        for t in set(threading.enumerate()) - before:
            t.join(5)

    def final(self, e, text, alt):
        e.close()
        self.app._handle(text, {"alt": alt, "early": e, "strong": True})


class ActTest(Base):
    def test_done_early_and_only_once(self):
        e = self.begin()
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        self.assertEqual(self.player.did, ["pause"])
        self.final(e, "Pause the video.", "pause the video")
        self.assertEqual(self.player.did, ["pause"])             # never a second time
        self.assertEqual(self.app._log_command.call_args.args[0]["outcome"], "done")

    def test_the_final_words_go_on_or_turn_round(self):
        for final in ("Pause the video and open Notepad.", "Pause the video, no, play it.",
                      "Don't pause the video.", "Pause the video on Spotify.", "Video mat roko.",
                      "वीडियो मत रोको"):
            with self.subTest(final):
                self.player.did.clear()
                self.player.status = "Playing"
                e = self.begin()
                self.pause_for_breath(e, "Pause the video.", "pause the video")
                with mock.patch.object(self.app, "_run_plan", return_value=None):
                    self.final(e, final, final)
                self.assertEqual(self.player.did[:2], ["pause", "resume"])

    def test_what_never_acts_early(self):
        for t in ("Don't pause the video.", "Play.", "Play the video.", "Next song.",
                  "Pause the video and", "Mute.", "Full screen.", "Video mat roko.",
                  "Wait, pause the video.", "Close the tab.", "Message mom I'm late.",
                  "वीडियो रोको", "Pause the video, no", "Delete the file."):
            with self.subTest(t):
                e = self.begin()
                self.pause_for_breath(e, t, t)
                self.assertEqual((self.player.did, self.ran, self.volume), ([], [], [0.30]))
                e.drop()

    def test_the_hearings_must_agree(self):
        e = self.begin()
        self.pause_for_breath(e, "Pause the video.", "play the video")
        self.pause_for_breath(e, "Pause the video.", "")
        self.assertEqual(self.player.did, [])

    def test_the_cloud_is_only_late(self):
        """Measured on his PC (22 Dec): Scribe's live text often lacks the last words until
        its final. The two local hearings agree and it says nothing else: no waiting."""
        e = self.begin()
        t0 = time.monotonic()
        self.pause_for_breath(e, "Pause the", "pause the video")
        self.assertEqual(self.player.did, ["pause"])
        self.assertLess(time.monotonic() - t0, 0.15)
        self.final(e, "Pause the video.", "pause the video")
        self.assertEqual(self.player.did, ["pause"])

    def test_late_and_the_local_hearings_differ(self):
        e = self.begin()
        self.pause_for_breath(e, "Pause the", "pause the video", partial="pause the radio")
        self.assertEqual(self.player.did, [])
        self.pause_for_breath(self.begin(), "Play the", "pause the video")
        self.assertEqual(self.player.did, [])

        """"volume 40" while he says "volume 40 ... 5": the first is put back."""
        e = self.begin()
        self.pause_for_breath(e, "Volume 40.", "volume 40")
        self.assertAlmostEqual(self.volume[0], 0.40)
        e.talking()
        self.pause_for_breath(e, "Volume 45.", "volume 45")      # one early action a command
        self.assertAlmostEqual(self.volume[0], 0.40)
        self.final(e, "Volume 45.", "volume 45")
        self.assertAlmostEqual(self.volume[0], 0.45)
        e = self.begin()
        self.pause_for_breath(e, "Volume 20.", "volume 20")
        self.final(e, "Volume 20, no, leave it.", "volume 20 no leave it")
        self.assertAlmostEqual(self.volume[0], 0.45)

    def test_volume_up_is_not_done_twice(self):
        e = self.begin()
        self.pause_for_breath(e, "Volume up.", "volume up")
        self.final(e, "Volume up.", "volume up")
        self.assertAlmostEqual(self.volume[0], 0.40)
        self.assertEqual(len(self.ran), 1)

    def test_never_suddenly_loud(self):
        e = self.begin()
        self.pause_for_breath(e, "Volume 100.", "volume 100")
        self.assertEqual(self.volume, [0.30])
        self.final(e, "Volume 100.", "volume 100")
        self.assertEqual(self.volume, [1.0])

    def test_a_window_goes_down_and_comes_back(self):
        st = {"front": 5, "small": False}

        def run(name, args=None):
            def go():
                st.update(small=args["action"] == "minimize")
            return Plan("Minimize", go)
        self.app.tools.plan = run
        hit = ("window", {"action": "minimize", "app": "notepad"})
        lane = lambda t, a=None, s=None, *x, **k: hit if "notepad" in t.lower() and \
            "and" not in t.split() else None                    # noqa: E731
        back = []
        with mock.patch.object(self.app, "_habit_lane", lane), \
                mock.patch.object(control, "find_window", lambda app: 7), \
                mock.patch.object(control, "front_and_small",
                                  lambda h: (st["front"], st["small"])), \
                mock.patch.object(control, "put_back", lambda *a: back.append(a)):
            e = self.begin()
            self.pause_for_breath(e, "Minimize Notepad.", "minimize notepad")
            self.assertTrue(st["small"])
            self.assertIsNone(e.settle("Minimize Notepad and Word.", "x"))
            self.assertEqual(back, [(7, False, 5)])
            st["small"], hit = False, ("window", {"action": "minimize"})     # no app named
            e = self.begin()
            self.pause_for_breath(e, "Minimize Notepad.", "minimize notepad")
            self.assertFalse(st["small"])

    def test_terminate_or_no_command_puts_it_back(self):
        e = self.begin()
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        e.drop_soon("terminate")
        for _ in range(100):
            if self.player.did == ["pause", "resume"]:
                break
            time.sleep(0.01)
        e.drop()
        self.assertEqual(self.player.did, ["pause", "resume"])

    def test_an_action_that_shows_no_result_is_undone(self):
        self.player.pause = lambda t: self.player.did.append("tried") or 0
        e = self.begin()
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        self.assertIsNone(e._acted)

    def test_not_while_another_command_runs_or_after_the_final_words(self):
        e = self.begin()
        with self.app._busy:
            self.pause_for_breath(e, "Pause the video.", "pause the video")
        e = self.begin()
        e.settle("x", "x")
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        self.assertEqual(self.player.did, [])

    def test_the_replay_only_notes_when(self):
        self.app.stub = True
        e = self.begin()
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        self.assertEqual(self.player.did, [])
        self.assertIsNotNone(e.settle("Pause the video.", "pause the video"))
        self.assertIn("effect", e.times.at)

    def test_only_the_parts_that_are_on(self):
        e = self.begin(way=realtime.Way({"prepare"}))
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        e.talking()
        self.pause_for_breath(e, "What a lovely sunset poem.", "what a lovely sunset poem")
        self.assertEqual((self.player.did, self.brain.early), ([], []))


class AskTest(Base):
    Q = "Find me a good dal recipe on Google"

    def test_the_same_words_use_the_early_answer(self):
        e = self.begin()
        self.pause_for_breath(e, self.Q, self.Q)
        self.assertEqual(self.brain.early, [self.Q])
        self.assertEqual(self.ran, [])                       # nothing runs on a guess
        got = e.take(self.Q + ".", {"alt": self.Q.lower()})
        self.assertEqual(got, self.brain.answer)
        self.assertEqual(e.waste.read()["used"], 1)
        self.assertIn("asked", e.times.at)

    def test_a_used_answer_that_says_ignore_is_counted_as_wasted(self):
        self.brain.answer = ("ignore", {})
        e = self.begin()
        self.pause_for_breath(e, self.Q, self.Q)
        self.assertEqual(e.take(self.Q + ".", {"alt": self.Q.lower()}), ("ignore", {}))
        d = e.waste.read()
        self.assertEqual((d["used"], d["made"]), (0, 1))
        self.assertAlmostEqual(d["wasted_usd"], 0.0003)

    def test_the_no_wake_month_adds_up_and_starts_a_new_month_at_zero(self):
        import time as _t
        clock = [_t.strptime("2026-12-22", "%Y-%m-%d")]
        m = early.NoWake(self.dir / "m.json", clock=lambda: clock[0])
        m.add(0.1)
        self.assertTrue(early.NoWake(self.dir / "m.json", clock=lambda: clock[0]).usd() == 0.1)
        self.assertFalse(m.left(0.1 * 88.0))
        clock[0] = _t.strptime("2027-01-02", "%Y-%m-%d")
        self.assertEqual(m.usd(), 0.0)

    def test_claude_never_gets_half_the_words(self):
        for partial in (self.Q, "find me a good doll recipe on google"):
            self.brain.early.clear()
            e = self.begin()
            self.pause_for_breath(e, "Find me a good dal", self.Q, partial=partial)
            self.assertEqual(self.brain.early, [self.Q])
            self.assertIsNotNone(e.take(self.Q + ".", {"alt": self.Q}))

    def test_other_words_ask_again(self):
        for text, meta in ((self.Q + " and Bing", {"alt": self.Q}),
                           (self.Q, {"alt": "find me a dull recipe"}),
                           (self.Q, {"alt": self.Q, "hindi": "दाल"})):
            e = self.begin()
            self.pause_for_breath(e, self.Q, self.Q)
            self.assertIsNone(e.take(text, meta))
            e.drop()
            self.assertEqual(e.times.facts["thrown"], 1)
            self.assertEqual(e.times.facts["thrown_microusd"], 300)
            self.assertNotIn("asked", e.times.at)
        self.assertAlmostEqual(e.waste.read()["wasted_usd"], 0.0009)

    def test_the_caps(self):
        e = self.begin()
        for k in range(4):
            self.pause_for_breath(e, f"{self.Q} {k}", f"{self.Q} {k}")
            e.talking()
        self.assertEqual(len(self.brain.early), 2)
        e.waste.note(False, 99.0)
        self.brain.early.clear()
        e2 = self.begin()
        self.pause_for_breath(e2, self.Q, self.Q)
        self.assertEqual(self.brain.early, [])

    def test_an_answer_too_late_or_stopped_is_not_waited_for(self):
        self.brain.delay = 0.6
        e = self.begin()
        self.live.partial, self.local = self.Q, self.Q
        e.quiet(lambda: [0.0], self.Q, self.live)
        for _ in range(100):
            if self.brain.early:
                break
            time.sleep(0.01)
        stop = threading.Event()
        stop.set()
        self.assertIsNone(e.take(self.Q, {"alt": self.Q}, stop))
        time.sleep(0.7)

    def test_a_refused_early_call_falls_back(self):
        self.brain.prepare = mock.Mock(side_effect=RuntimeError("no"))
        e = self.begin()
        self.pause_for_breath(e, self.Q, self.Q)
        self.assertIsNone(e.take(self.Q, {"alt": self.Q}))


class HoldSecretTest(unittest.TestCase):
    def test_remember_x_waits_for_the_rest(self):
        for said in ("remember hunter two", "type 4821", "write hunter two", "save my pin"):
            self.assertTrue(early._unfinished_secret(said), said)
        for said in ("write a note to mom", "remember that I like tea", "open notepad"):
            self.assertFalse(early._unfinished_secret(said), said)

    def test_use_enter_set_put_wait_too(self):
        for said in ("use falcon", "enter hunter two", "set falcon", "put falcon"):
            self.assertTrue(early._unfinished_secret(said), said)
        self.assertFalse(early._unfinished_secret("use falcon as my note"), "use falcon as my note")


class BadFiguresTest(unittest.TestCase):
    def test_nan_and_infinity_count_as_zero(self):
        import json, tempfile, time as _t
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        clock = lambda: _t.strptime("2026-12-22", "%Y-%m-%d")
        (d / "m.json").write_text('{"month": "2026-12", "usd": NaN}', "utf-8")
        m = early.NoWake(d / "m.json", clock=clock)
        self.assertEqual(m.usd(), 0.0)
        self.assertTrue(m.left(1.0))
        (d / "m2.json").write_text('{"month": "2026-12", "usd": Infinity}', "utf-8")
        self.assertEqual(early.NoWake(d / "m2.json", clock=clock).usd(), 0.0)
        (d / "w.json").write_text(
            '{"month": "2026-12", "made": NaN, "used": Infinity, "wasted_usd": NaN}', "utf-8")
        w = early.Waste(d / "w.json", clock=clock)
        self.assertEqual(w.read(), {"month": "2026-12", "made": 0, "used": 0, "wasted_usd": 0.0})
        self.assertTrue(w.left(1.0))
        w.note(False, 0.5)
        self.assertEqual(w.read()["wasted_usd"], 0.5)


class BeginTest(unittest.TestCase):
    def test_when_there_is_no_early_work(self):
        def lis(**k):
            return SimpleNamespace(**{**dict(
                _way=ALL, _quiet=object(), _follow=False, _pause_only=False, _unsure=False,
                _wake_voice=0.0, _times=None,
                voice=SimpleNamespace(cfg={"enabled": False}, enrolled=True)), **k})
        app = SimpleNamespace(cfg={}, _pending=None, dry_run=False)
        self.assertIsNotNone(early.begin(lis(), app))
        strict = SimpleNamespace(cfg={"enabled": True}, enrolled=True)
        for bad in (lis(_follow=True), lis(_pause_only=True), lis(_unsure=True),
                    lis(_way=realtime.BEFORE), lis(_way=realtime.Way({"smart_end"})),
                    lis(voice=strict), lis(_quiet=None)):
            self.assertIsNone(early.begin(bad, app))
        self.assertIsNone(early.begin(lis(), SimpleNamespace(cfg={}, _pending=None,
                                                             dry_run=True)))
        self.assertIsNone(early.begin(lis(), SimpleNamespace(
            cfg={}, _pending={"confirm": 1}, dry_run=False)))


class CommitOnlyTest(Base):
    way = realtime.Way({"commit"})

    def test_only_whisper_hears_early(self):
        e = self.begin()
        self.pause_for_breath(e, "Pause the video.", "pause the video")
        self.assertTrue(e._hear["done"].is_set())
        e.talking()
        self.pause_for_breath(e, "What a lovely sunset poem.", "what a lovely sunset poem")
        self.assertEqual((self.player.did, self.brain.early, self.ran), ([], [], []))


if __name__ == "__main__":
    unittest.main()
