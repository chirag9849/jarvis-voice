"""The learning pieces wired into the app (design note: "do 2,4"): every
command labelled in the background, memorized commands answered with no model (and never
for a screen task, a chat, either safety tier, an answer, an unsure wake...), "how much is
local now" in the box, the smart wait, the media check after a play / pause, and the idle
replay through the backup brain's loader.

Fakes only: a temp data folder (never data/), a fake overlay / brain / tools, a fake media
list, a fake llama-server behind the real LocalBackup, fake clocks. No mic, no network, no
GPU, no Claude, no real windows or media.
"""
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import app as app_mod
from jarvis import brain, commands, confirm, idlereplay, learnlocal
from jarvis.config import DEFAULTS
from jarvis.media import Session

from test_idlereplay import make_data
from test_learnlocal import NF_PAUSED, PAUSE, SURE, YT_PLAYING, Builder, at, ts
from test_stress_helpers import FakeBrain, FakeTools, make_app, quiet_logs

SURE_META = {"stock": 0.5, "personal": 0.99, "voice": 0.7, "echo": "voice", "strong": True,
             "unsure": False}
UNSURE_META = dict(SURE_META, stock=0.03, unsure=True)


def confirmed_pauses(folder: Path, n: int = 3, **kw) -> Builder:
    """n confirmed "Pause the video." while YouTube plays (both hearings, a check line)."""
    b = Builder()
    for k in range(n):
        b.command(k * 60, "Pause the video.", "media", PAUSE, ok=["check: ok media pause"],
                  **kw)
    b.write(folder)
    return b


class FakeLane:
    """lookup / refresh / progress_text, recorded."""

    def __init__(self, hit=None, memorized=True, error=None):
        self.cfg = dict(learnlocal.DEFAULTS, memorized=memorized)
        self.hit, self.error = hit, error
        self.lookups, self.refreshes = [], []
        self.items, self.memo, self.route = [], {}, {"local_first": []}
        self.refreshed_at = 1.0

    def lookup(self, text, alt=None, context=None, unsure=False, answering=False):
        self.lookups.append((text, alt, context, unsure, answering))
        if self.error:
            raise self.error
        return self.hit

    def refresh(self, write=True):
        self.refreshes.append(write)

    def progress_text(self):
        return "Last 7 days: 2 of 10 commands (20%) were decided on this PC without Claude."


class RecordingEvent(threading.Event):
    """An event whose wait() records the timeout and returns at once (never really waits)."""

    def __init__(self):
        super().__init__()
        self.waits = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return self.is_set()


class TempCase(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_learn_wiring_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def app(self, brain_=None, tools=None):
        a = make_app(self.tmp, brain=brain_, tools=tools)
        a._flash = mock.Mock()
        return a

    def logged(self):
        p = self.tmp / "command_log.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]


# ---- "how much is local now" -------------------------------------------------------------

class PhraseTest(unittest.TestCase):
    YES = ["How much is local now?", "Hey Jarvis, how much is local now", "how much is local",
           "How much runs locally?", "how much of it is local now", "how much is on the "
           "local model", "how much has moved to the local model", "how much is decided "
           "locally", "how much can you do without Claude", "local progress", "show me the "
           "local progress", "how local are we now", "how's the local model doing",
           "kitna local hai", "How much is offline now?", "tell me how much is local now"]
    NO = ["how much is a local train ticket", "what's the local time", "play local songs",
          "how much does the local pizza cost", "how much is it", "local news",
          "how much is Netflix", "search local restaurants", "how much did we spend",
          "how local is this coffee shop", "how much local storage is left"]

    def test_the_phrase_works_while_the_model_decides_everything(self):
        for said in self.YES:
            self.assertEqual(commands.match(said, "model"), ("local_progress", {}), said)

    def test_other_talk_is_left_alone(self):
        for said in self.NO:
            m = commands.match(said, "model")
            self.assertFalse(m and m[0] == "local_progress", said)
            m = commands.match(said)                         # rules mode too
            self.assertFalse(m and m[0] == "local_progress", said)

    def test_it_is_one_of_the_always_on_rules(self):
        self.assertEqual(commands.SAFETY_RULES, 11)       # + the Guardian, equity (2026-11-19), Relay (2026-11-28)
        rx, build = commands._COMPILED[7]
        self.assertTrue(rx.match(commands.normalize("how much is local now")))
        self.assertEqual(build(None), ("local_progress", {}))
        self.assertEqual(commands.match("pause the video"), ("media", {"action": "pause"}))


# ---- the lane: never lists, retries, replays -----------------------------------------------

class SafeTest(unittest.TestCase):
    def test_what_is_never_memorized(self):
        never = [("screen_task", "close this tab", {"goal": "close this tab"}),
                 ("whatsapp_open", "open my chat with Mom", {"contact": "Mom"}),
                 ("steps", "pause and full screen", {"steps": []}),
                 ("answer", "what time is it", {"text": "4 PM"}),
                 ("theme", "switch theme", {"name": "glass"}),
                 ("confirmed", "allowed allowed", {}),
                 ("wifi_connect", "connect to home wifi", {"network": "home"}),
                 ("app_control", "like this video", {"app": "youtube", "action": "like"}),
                 ("app_control", "subscribe to him", {"app": "youtube", "action": "subscribe"}),
                 ("app_control", "press f", {"app": "youtube", "action": "other", "keys": "f"}),
                 ("media", "pause and close this tab", PAUSE),          # easier tier words
                 ("open_app", "delete my downloads folder", {"name": "explorer"}),   # hard
                 ("media", "turn off the wifi and pause", PAUSE)]
        for tool, said, args in never:
            self.assertFalse(learnlocal._safe(tool, said, args), (tool, said))
        for tool, said, args in [("media", "Pause the video.", PAUSE),
                                 ("app_control", "full screen", {"app": "youtube",
                                                                  "action": "full_screen"}),
                                 ("spotify_play", "play Kesariya on Spotify",
                                  {"query": "Kesariya"}),
                                 ("volume", "volume up", {"direction": "up"})]:
            self.assertTrue(learnlocal._safe(tool, said, args), (tool, said))

    def test_a_confirmed_like_is_never_memorized(self):
        tmp = Path(tempfile.mkdtemp(prefix="jarvis_learn_like_"))
        try:
            b = Builder()
            for k in range(4):
                b.command(k * 60, "Like this video.", "app_control",
                          {"app": "youtube", "action": "like"}, ok=["check: ok"])
            b.write(tmp)
            lane = learnlocal.LocalLane(tmp, {"memorized": True}, clock=lambda: ts(5000))
            lane.refresh(write=False)
            self.assertEqual(lane.memo, {})
            self.assertIsNone(lane.lookup("Like this video.", None, YT_PLAYING))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class LaneWiringTest(TempCase):
    def lane(self, clock, **cfg):
        lane = learnlocal.LocalLane(self.tmp, dict({"memorized": True}, **cfg), clock=clock)
        lane.refresh(write=False)
        return lane

    def test_the_same_words_again_soon_go_to_claude(self):
        confirmed_pauses(self.tmp)
        now = [ts(5000)]
        lane = self.lane(lambda: now[0])
        self.assertEqual(lane.lookup("Pause the video.", None, YT_PLAYING), ("media", PAUSE))
        now[0] += 10                                   # a retry: maybe it was wrong
        self.assertIsNone(lane.lookup("Pause the video.", None, YT_PLAYING))
        now[0] += confirm.RETRY_S                      # later: memorized again
        self.assertEqual(lane.lookup("pause the video", None, YT_PLAYING), ("media", PAUSE))

    def test_replayed_local_answers_confirm_commands_like_live_ones(self):
        # Hearings agree, no check line, no live local answer and Claude's line rotated
        # out of jarvis.log: one signal, so unknown.
        b = Builder()
        ids = [b.command(k * 60, "Play Netflix.", "media", {"action": "play", "app": "netflix"},
                         context=NF_PAUSED, local=False, claude=False) for k in range(3)]
        b.write(self.tmp)
        lane = self.lane(lambda: ts(5000))
        self.assertEqual({i.label for i in lane.items}, {"unknown"})
        # The idle replay's answers (the local model chose the same): two signals.
        with open(self.tmp / learnlocal.REPLAY_FILE, "w", encoding="utf-8") as f:
            for cid in ids:
                f.write(json.dumps({"id": cid, "model": "small.gguf", "t": at(4000, None),
                                    "local": {"tool": "media", "args": {"action": "play",
                                                                        "app": "netflix"}}})
                        + "\n")
        lane = self.lane(lambda: ts(5000))
        self.assertEqual({i.label for i in lane.items}, {"confirmed"})
        self.assertEqual(lane.lookup("Play Netflix", None, YT_PLAYING),
                         ("media", {"action": "play", "app": "netflix"}))

    def test_a_replay_that_disagrees_confirms_nothing(self):
        b = Builder()
        ids = [b.command(k * 60, "Play Netflix.", "media", {"action": "play", "app": "netflix"},
                         context=NF_PAUSED, local=False, claude=False) for k in range(3)]
        b.write(self.tmp)
        with open(self.tmp / learnlocal.REPLAY_FILE, "w", encoding="utf-8") as f:
            for cid in ids:
                f.write(json.dumps({"id": cid, "model": "m", "t": at(4000, None),
                                    "local": {"tool": "ignore", "args": {}}}) + "\n")
        lane = self.lane(lambda: ts(5000))
        self.assertEqual({i.label for i in lane.items}, {"unknown"})
        self.assertEqual(lane.memo, {})

    def test_two_refreshes_at_once_are_one_after_the_other(self):
        confirmed_pauses(self.tmp)
        lane = learnlocal.LocalLane(self.tmp, {"memorized": True}, clock=lambda: ts(5000))
        errors = []

        def go():
            try:
                lane.refresh(write=True)
            except Exception as e:                     # pragma: no cover - the failure
                errors.append(e)
        threads = [threading.Thread(target=go) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(errors, [])
        rows = (self.tmp / "confirmed.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 3)
        self.assertFalse(list(self.tmp.glob("*.tmp")))

    def test_progress_line_says_when_memorized_is_off(self):
        confirmed_pauses(self.tmp)
        on = self.lane(lambda: ts(5000)).progress_text()
        off = self.lane(lambda: ts(5000), memorized=False).progress_text()
        self.assertNotIn("memorized answers are off", on)
        self.assertIn("memorized answers are off", off)
        for text in (on, off):
            self.assertNotIn(chr(0x2014), text)              # no long dashes in the box


class ConfirmLogTest(unittest.TestCase):
    def test_a_replay_session_is_a_boundary(self):
        lines = [f"{at(0, 0)} INFO final 'Pause the video.' (150 ms)",
                 f"{at(1, 0)} INFO heard 'Pause the video.' -> media {PAUSE!r} (model)",
                 f"{at(2, 0)} INFO local replay: starting, 9 commands for small.gguf",
                 f"{at(3, 0)} INFO model 600 ms: " + json.dumps({"tool": "ignore", "args": {}})]
        facts = confirm.parse_log(lines)
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0].local, [])

    def test_the_media_check_lines(self):
        for line, ok, bad in (("check: ok media pause (youtube)", True, False),
                              ("check: no media pause (youtube)", False, True)):
            facts = confirm.parse_log([
                f"{at(1, 0)} INFO heard 'Pause the video.' -> media {PAUSE!r} (memorized)",
                f"{at(2, 0)} INFO {line}"])
            self.assertEqual(facts[0].source, "memorized")
            self.assertEqual(confirm.check_result(facts[0], "media", PAUSE), (ok, bad))

    def test_media_check(self):
        playing = Session("Brave", "Playing", "A video")
        paused = Session("Brave", "Paused", "A video")
        spotify = Session("Spotify.exe", "Playing", "Song", "Artist")
        self.assertTrue(confirm.media_check("media", PAUSE, [paused, spotify]))
        self.assertFalse(confirm.media_check("media", PAUSE, [playing]))
        self.assertTrue(confirm.media_check("media", {"action": "play", "app": "youtube"},
                                            [playing]))
        self.assertIsNone(confirm.media_check("media", PAUSE, [spotify]))   # nothing to see
        self.assertIsNone(confirm.media_check("app_control", {"action": "full_screen"}, []))


# ---- the app: memorized commands ---------------------------------------------------------------

class MemorizedAppTest(TempCase):
    def test_a_memorized_command_runs_with_no_model(self):
        brain_, tools = FakeBrain(("media", {"action": "play"})), FakeTools()
        a = self.app(brain_, tools)
        a.lane = FakeLane(hit=("media", PAUSE))
        a._context_now = lambda: YT_PLAYING
        a.handle("Pause the video.", dict(SURE_META, alt="Pause the video."))
        self.assertEqual(brain_.calls, 0)
        self.assertEqual(tools.ran, ["media"])
        self.assertEqual(a.lane.lookups, [("Pause the video.", "Pause the video.", YT_PLAYING,
                                           False, False)])
        row = self.logged()[-1]
        self.assertEqual((row["tool"], row["args"], row["source"], row["brain"]),
                         ("media", PAUSE, "memorized", "memorized"))
        self.assertEqual(row["context"], YT_PLAYING)
        self.assertTrue(row["outcome"].startswith("done"))

    def test_never_after_an_unsure_wake_or_for_an_answer(self):
        brain_ = FakeBrain(("media", PAUSE))
        a = self.app(brain_)
        a.lane = FakeLane(hit=("media", PAUSE))
        a.handle("Pause the video.", dict(UNSURE_META, alt="Pause the video."))
        self.assertEqual((a.lane.lookups, brain_.calls), ([], 1))
        a._pending = {"request": "play something", "question": "Which one?", "rounds": 1,
                      "at": time.monotonic()}
        a.handle("Pause the video.", dict(SURE_META))
        self.assertEqual((a.lane.lookups, brain_.calls), ([], 2))

    def test_off_or_no_answer_or_a_broken_store_asks_the_brain(self):
        for lane in (FakeLane(hit=("media", PAUSE), memorized=False), FakeLane(hit=None),
                     FakeLane(error=RuntimeError("bad store")), None):
            brain_ = FakeBrain(("media", PAUSE))
            a = self.app(brain_)
            a.lane = lane
            a.handle("Pause the video.", dict(SURE_META))
            self.assertEqual(brain_.calls, 1, lane)
            self.assertEqual(self.logged()[-1]["source"], "model")

    def test_no_brain_yet(self):
        a = self.app()
        a.brain = None
        a.lane = FakeLane(hit=("media", PAUSE))
        a.handle("Pause the video.", dict(SURE_META))
        self.assertEqual(self.logged()[-1]["source"], "memorized")
        a.lane = FakeLane(hit=None)
        a.handle("Play the video.", dict(SURE_META))
        self.assertEqual(self.logged()[-1]["outcome"], "no model")

    def test_end_to_end_with_the_real_store(self):
        data = self.tmp / "data"
        confirmed_pauses(data)
        now = [ts(5000)]
        brain_, tools = FakeBrain(("media", {"action": "pause", "app": "netflix"})), FakeTools()
        a = self.app(brain_, tools)
        a.lane = learnlocal.LocalLane(data, {"memorized": True}, clock=lambda: now[0])
        a.lane.refresh(write=False)
        a._context_now = lambda: YT_PLAYING
        a.handle("Pause the video.", dict(SURE_META, alt="Pause the video."))
        self.assertEqual((brain_.calls, self.logged()[-1]["source"]), (0, "memorized"))
        # The two hearings differ: not sure of the words, Claude decides.
        a.handle("Pause the video.", dict(SURE_META, alt="Paulus video."))
        self.assertEqual((brain_.calls, self.logged()[-1]["source"]), (1, "model"))
        # Nothing plays any more: the memorized "pause YouTube" doesn't fit.
        now[0] += 60
        a._context_now = lambda: "Right now: Paused: YouTube in Brave (X). In front: Claude."
        a.handle("Pause the video.", dict(SURE_META))
        self.assertEqual(brain_.calls, 2)


# ---- the app: "how much is local now" ---------------------------------------------------------

class ProgressAppTest(TempCase):
    def test_the_box_shows_the_progress_in_full(self):
        brain_ = FakeBrain()
        a = self.app(brain_)
        a.lane = FakeLane()
        a.handle("Hey Jarvis, how much is local now?", dict(SURE_META))
        self.assertEqual(brain_.calls, 0)                       # a fixed phrase
        text = a.lane.progress_text()
        a._flash.assert_called_once_with(text, reading=True, full=True)
        row = self.logged()[-1]
        self.assertEqual((row["tool"], row["source"]), ("local_progress", "rule"))

    def test_with_the_real_store_and_none(self):
        confirmed_pauses(self.tmp / "data")
        a = self.app()
        a.lane = learnlocal.LocalLane(self.tmp / "data", {"memorized": True},
                                      clock=lambda: ts(5000))   # never refreshed yet
        a.handle("how much is local", dict(SURE_META))
        text = a._flash.call_args[0][0]
        self.assertIn("Confirmed commands: 3", text)
        self.assertTrue((self.tmp / "data" / "confirmed.jsonl").exists())   # its temp folder
        a = self.app()
        a.lane = None
        a.handle("how much is local now", dict(SURE_META))
        self.assertEqual(a._flash.call_args[0][0], learnlocal.NOT_RUNNING)

    def test_quiet_after_an_unsure_wake(self):
        a = self.app()
        a.lane = FakeLane()
        a.handle("how much is local now", dict(UNSURE_META))
        a._flash.assert_not_called()
        row = self.logged()[-1]
        self.assertEqual((row["tool"], row["model_said"]), ("ignore", ["local_progress", {}]))


# ---- the app: the smart wait ---------------------------------------------------------------

class PaceAppTest(TempCase):
    def run_one(self, answer, meta=SURE_META, smart=True):
        a = self.app(FakeBrain(answer))
        a.cfg["overlay"]["hold_ms"] = 900
        if not smart:
            a.cfg["learn"] = {"smart_wait": False}
        a._cancel = RecordingEvent()
        cut = RecordingEvent()
        a._cut_event = lambda: cut
        a.handle("do it", dict(meta))
        return a._cancel.waits, cut.waits

    def test_waits(self):
        waits, linger = self.run_one(("media", PAUSE))
        self.assertEqual(waits[0], 0.0)                       # undone in one word: at once
        self.assertEqual(len(linger), 1)
        self.assertGreater(linger[0], 0.5)                     # the box stays ~0.7 s
        waits, _ = self.run_one(("youtube_play", {"query": "x"}))
        self.assertAlmostEqual(waits[0], 0.3)                  # starts something: short
        waits, linger = self.run_one(("remember", {"text": "x", "kind": "fact"}))
        self.assertAlmostEqual(waits[0], 0.9)                  # the rest: the full hold
        self.assertEqual(linger, [])
        waits, _ = self.run_one(("media", PAUSE), meta=dict(UNSURE_META))
        self.assertAlmostEqual(waits[0], 0.9)                  # maybe talk: full hold
        waits, linger = self.run_one(("media", PAUSE), smart=False)
        self.assertAlmostEqual(waits[0], 0.9)                  # [learn] smart_wait = false
        self.assertEqual(linger, [])

    def test_steps_take_the_longest_wait(self):
        steps = {"steps": [{"tool": "app_control", "args": {"app": "youtube",
                                                            "action": "exit_full_screen"}},
                           {"tool": "youtube_play", "args": {"query": "x"}}]}
        waits, _ = self.run_one(("steps", steps))
        self.assertAlmostEqual(waits[0], 0.3)


# ---- the app: the media check after a play / pause ---------------------------------------------

class SyncThread:
    """threading.Thread that runs its target at start(), on this thread."""

    def __init__(self, target=None, daemon=None, name=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class MediaCheckTest(TempCase):
    def check(self, entry, sessions, on=True, dry=False):
        a = self.app()
        a._media_checks, a.dry_run, a.MEDIA_CHECK_S = on, dry, 0.0
        fake = SimpleNamespace(sessions=lambda: sessions)
        with mock.patch("jarvis.media.shared", lambda: fake), \
                mock.patch.object(app_mod.threading, "Thread", SyncThread) as th, \
                self.assertLogs("jarvis", "DEBUG") as logs:
            app_mod.log.debug("start")
            a._learn_after(entry)
        return [x.split(":", 2)[-1] for x in logs.output if "check:" in x], a

    def entry(self, **kw):
        return dict({"heard": "Pause the video.", "tool": "media", "args": dict(PAUSE),
                     "source": "model", "outcome": "done"}, **kw)

    def test_ok_and_no(self):
        out, a = self.check(self.entry(), [Session("Brave", "Paused", "A failed video")])
        self.assertEqual(out, ["check: ok media pause (youtube)"])   # never the title
        self.assertTrue(a._learn_dirty)
        out, _ = self.check(self.entry(), [Session("Brave", "Playing", "A video")])
        self.assertEqual(out, ["check: no media pause (youtube)"])
        out, _ = self.check(self.entry(source="memorized",
                                       args={"action": "play", "app": "netflix"}),
                            [Session("Brave", "Playing", "Netflix")])
        self.assertEqual(out, ["check: ok media play (netflix)"])

    def test_only_after_a_play_or_pause_that_ran(self):
        playing = [Session("Brave", "Playing", "A video")]
        for entry, on, dry in ((self.entry(outcome="failed: no"), True, False),
                               (self.entry(source="wake"), True, False),
                               (self.entry(tool="app_control", args={"action": "full_screen"}),
                                True, False),
                               (self.entry(args={"action": "next"}), True, False),
                               (self.entry(), False, False),           # tests, typed runs
                               (self.entry(), True, True)):            # dry runs
            out, _ = self.check(entry, playing, on, dry)
            self.assertEqual(out, [], entry)

    def test_nothing_listed_says_nothing(self):
        out, _ = self.check(self.entry(), [])
        self.assertEqual(out, [])


# ---- the app: the background refresh and the idle replay ----------------------------------

class LearnStepTest(TempCase):
    def test_refresh_after_the_retry_window_when_idle(self):
        a = self.app()
        a.lane = FakeLane()
        a._learn_after({"heard": "Pause the video.", "tool": "media", "args": {},
                        "source": "model", "outcome": "failed"})
        last = a._learn_last
        self.assertTrue(a._learn_dirty)
        self.assertFalse(a._learn_step(now=last + 10))        # inside the retry window
        a._busy.acquire()
        self.assertFalse(a._learn_step(now=last + 40))        # a command runs
        a._busy.release()
        a.listener = SimpleNamespace(state="listening")
        self.assertFalse(a._learn_step(now=last + 40))        # he's talking
        a.listener = None
        self.assertTrue(a._learn_step(now=last + 40))
        self.assertEqual(a.lane.refreshes, [True])
        self.assertFalse(a._learn_step(now=last + 80))        # nothing new
        a.dry_run = True
        a._learn_dirty = True
        self.assertTrue(a._learn_step(now=last + 80))
        self.assertEqual(a.lane.refreshes, [True, False])     # dry runs write nothing

    def test_a_wake_pause_is_not_a_command(self):
        a = self.app()
        a._learn_after({"heard": "(Hey Jarvis while a video or song was playing)",
                        "tool": "media", "source": "wake"})
        self.assertFalse(a._learn_dirty)

    def test_busy_for_the_replay(self):
        self.assertFalse(self.app()._learn_busy())
        for what, setup in (("a command", lambda a: a._busy.acquire()),
                            ("a question", lambda a: setattr(a, "_pending", {"q": 1})),
                            ("being heard", lambda a: setattr(a, "_flight", {"gen": 1})),
                            ("sound down", lambda a: setattr(a, "_duck", {"strong": True})),
                            ("listening", lambda a: setattr(a, "listener",
                                                            SimpleNamespace(state="busy"))),
                            ("a command 20 s ago",
                             lambda a: setattr(a, "_learn_last", time.time() - 20))):
            a = self.app()
            setup(a)
            self.assertTrue(a._learn_busy(), what)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def now(self):
        return self.t

    def wait(self, event, timeout):
        return event.wait(0)


class FakeLlama:
    """llama-server without a process: start / alive / decide / stop."""
    started = 0

    def __init__(self, world, cfg):
        self.w, self.cfg, self.running = world, cfg, False

    def start(self, warm=True, cancel=None):
        self.w["events"].append("start")
        self.running = True

    def alive(self):
        return self.running

    def prime(self):
        pass

    def decide(self, text, memory, **kw):
        assert self.running and memory is None
        self.w["asked"].append((text, kw.get("context") is not None))
        hook = self.w.get("hook")
        if hook:
            hook(len(self.w["asked"]))
        return "media", {"action": "pause"}

    def stop(self):
        if self.running:
            self.running = False
            self.w["events"].append("stop")


class ReplayWiringTest(TempCase):
    def setUp(self):
        super().setUp()
        self.data = self.tmp / "data"
        self.data.mkdir()
        make_data(self.data)                         # 9 confirmed commands
        for p in (mock.patch.object(brain, "gaming", lambda: None),
                  mock.patch.object(brain, "gpu_lend", lambda: None),
                  mock.patch.object(idlereplay.IdleReplay, "start", lambda self: None)):
            p.start()
            self.addCleanup(p.stop)
        self.world = {"events": [], "asked": []}
        llm = dict(DEFAULTS["llm"], port=0)
        self.backup = brain.LocalBackup(llm, idle_s=None, clock=FakeClock(),
                                        make=lambda cfg: FakeLlama(self.world, cfg))
        self.a = self.app(SimpleNamespace(backup_loader=self.backup))
        self.a.lane = learnlocal.LocalLane(self.data, {"replay_min_new": 5,
                                                       "replay_watch_s": 60.0},
                                           clock=lambda: ts(5000))
        self.a._learn_last = 0.0

    def replayer(self):
        self.a._start_replay()
        r = self.a.replayer
        self.assertIsNotNone(r)
        r.idle_input, r.full_screen, r.gpu_free = (lambda: 900.0), (lambda: False), \
            (lambda: 16000)
        r.clock = lambda: ts(5000)
        return r

    def records(self):
        p = self.data / learnlocal.REPLAY_FILE
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]

    def test_replays_through_the_backup_loader_and_lets_it_go(self):
        r = self.replayer()
        out = r.try_once()
        self.assertEqual((out["replayed"], out["errors"], out["reason"]), (9, 0, "finished"))
        self.assertEqual(self.world["events"], ["start", "stop"])   # loaded once, let go
        self.assertFalse(self.backup.is_loaded())
        self.assertEqual(self.backup._holds, 0)
        self.assertTrue(all(ctx for _, ctx in self.world["asked"]))  # with each context
        recs = self.records()
        self.assertEqual(len(recs), 9)
        self.assertTrue(all(x["model"] == self.backup.model_name for x in recs))

    def test_a_real_command_wins(self):
        def hook(n):
            if n == 3:
                self.backup._count("_real", 1)        # a command now waits for it
        self.world["hook"] = hook
        r = self.replayer()
        out = r.try_once()
        self.assertEqual(out["reason"], "the backup brain is needed")
        self.assertEqual(out["errors"], 0)
        recs = self.records()
        self.assertEqual(len(recs), 3)
        self.assertFalse(any("error" in x for x in recs))
        self.backup._count("_real", -1)

    def test_not_while_jarvis_is_in_use_or_a_game_runs(self):
        r = self.replayer()
        self.a._learn_last = time.time()               # a command a moment ago
        self.assertIsNone(r.try_once())
        self.assertIn("busy", r.reason)
        self.a._learn_last = 0.0
        with mock.patch.object(brain, "gaming", lambda: "cs2.exe"):
            self.assertIsNone(r.try_once())
            self.assertIn("game", r.reason)
        self.assertEqual(self.world["events"], [])

    def test_off_without_a_backup_loader_a_store_or_the_setting(self):
        for brain_, lane in ((SimpleNamespace(backup_loader=None), self.a.lane),
                             (SimpleNamespace(), self.a.lane),
                             (SimpleNamespace(backup_loader=self.backup), None)):
            a = self.app(brain_)
            a.lane = lane
            a._start_replay()
            self.assertIsNone(a.replayer)
        a = self.app(SimpleNamespace(backup_loader=self.backup))
        a.lane = learnlocal.LocalLane(self.data, {"auto_replay": False})
        a._start_replay()
        self.assertIsNone(a.replayer)

    def test_the_callbacks(self):
        loader = mock.Mock(model_name="b.gguf", cfg={"model_path": "models/b.gguf"})
        loader.decide.return_value = ("ignore", {})
        a = self.app(SimpleNamespace(backup_loader=loader))
        a.lane = learnlocal.LocalLane(self.data)
        a._start_replay()
        cb = a.replayer.loader
        cb.load()
        loader.load.assert_called_once_with("replay")
        item = SimpleNamespace(heard="Okay.", raw_context="ctx", heard_2="", answering=False,
                               heard_hi="")
        self.assertEqual(cb.decide(item), ("ignore", {}))
        loader.decide.assert_called_once_with("Okay.", None, why="replay", context="ctx",
                                              alt=None, answering=False, hindi=None)
        cb.unload()
        loader.release.assert_called_once_with()
        self.assertEqual(cb.model_name(), "b.gguf")
        self.assertEqual(cb.need_mb(), 6000)           # no such file: err towards not loading


class ShutdownTest(TempCase):
    def test_shutdown_lets_go_of_the_replay_first(self):
        a = self.app()
        order = []
        a.replayer = mock.Mock()
        a.replayer.stop.side_effect = lambda wait=0: order.append("replay")
        a.brain = mock.Mock()
        a.brain.stop.side_effect = lambda: order.append("brain")
        a.shutdown = app_mod.Jarvis.shutdown.__get__(a)
        with mock.patch.object(app_mod.time, "sleep"), \
                mock.patch.object(app_mod.threading, "Timer") as timer, \
                mock.patch("jarvis.games.stop"):
            a.shutdown()
        self.assertEqual(order, ["replay", "brain"])
        timer.assert_called_once()                     # the real exit never ran


if __name__ == "__main__":
    unittest.main()
