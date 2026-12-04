"""jarvis.idlereplay: replaying commands through the local model only while he's away,
stopping within a second when anything changes. Fakes for the input clock, games, busy,
graphics memory and the model loader; a temp data folder (never data/). Two read-only
Windows calls run for real (the ctypes signatures)."""
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from jarvis import idlereplay, learnlocal

T0 = datetime(2026, 11, 17, 21, 0, 0)
NOW = (T0 + timedelta(seconds=5000)).timestamp()
SURE = {"stock": 0.41, "personal": 0.9, "voice": 0.7, "echo": "voice"}
PAUSE = {"action": "pause", "app": "youtube"}
NETFLIX = {"action": "play", "app": "netflix"}
YT = "Right now: Playing: YouTube in Brave (X). In front: Brave (YouTube), X."


def at(sec, ms=None):
    t = T0 + timedelta(seconds=sec)
    return t.strftime("%Y-%m-%d %H:%M:%S") + (f",{ms:03d}" if ms is not None else "")


def make_data(folder: Path, n_pause=6, n_netflix=3):
    """Confirmed commands (both hearings agree, a check line), 60 s apart."""
    rows, lines = [], []
    k = 0
    for heard, args, n in (("Pause the video.", PAUSE, n_pause),
                           ("Play Netflix.", NETFLIX, n_netflix)):
        for _ in range(n):
            sec = k * 60
            rows.append({"t": at(sec), "heard": heard, "heard_2": heard, "answering": None,
                         "audio": f"20261117-21{k:04d}-{k:03d}", "wake": SURE,
                         "context": YT, "brain": "claude", "tool": "media", "args": args,
                         "source": "model", "outcome": "done"})
            lines.append(f"{at(sec + 1, 0)} INFO final {heard!r} (150 ms)")
            lines.append(f"{at(sec + 2, 0)} INFO heard {heard!r} -> media {args!r} (model)")
            lines.append(f"{at(sec + 3, 0)} INFO check: ok")
            k += 1
    (folder / "voice_log").mkdir(parents=True, exist_ok=True)
    (folder / "command_log.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (folder / "jarvis.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rows


class FakeLoader:
    def __init__(self, need=1000, on_decide=None, during_load=None):
        self.need, self.on_decide, self.during_load = need, on_decide, during_load
        self.calls, self.loaded, self.unloads = [], False, 0
        self.unloaded = threading.Event()

    def model_name(self):
        return "small.gguf"

    def need_mb(self):
        return self.need

    def is_loaded(self):
        return self.loaded

    def load(self):
        self.calls.append("load")
        if self.during_load:
            self.during_load(self)
        self.loaded = True

    def decide(self, item):
        self.calls.append(item.heard)
        if self.on_decide:
            self.on_decide(self, item)
        return ("media", {"action": "pause"}) if "Pause" in item.heard else ("ignore", {})

    def unload(self):
        self.unloads += 1
        self.loaded = False
        self.unloaded.set()


class Base(unittest.TestCase):
    CFG = {"replay_min_new": 5, "replay_min_new_day": 2, "replay_watch_s": 0.02,
           "replay_check_s": 0.01, "replay_margin_mb": 1024}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_idlereplay_"))
        make_data(self.tmp)
        self.state = {"idle": 900.0, "gaming": False, "busy": False, "needed": False,
                      "full": False, "gpu": 8000}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def runner(self, loader=None, **cfg):
        lane = learnlocal.LocalLane(self.tmp, dict(self.CFG, **cfg), clock=lambda: NOW)
        st = self.state

        def gaming():
            if isinstance(st["gaming"], Exception):
                raise st["gaming"]
            return st["gaming"]

        def idle():
            if isinstance(st["idle"], Exception):
                raise st["idle"]
            return st["idle"]
        self.loader = loader or FakeLoader()
        return idlereplay.IdleReplay(
            lane, self.loader, busy=lambda: st["busy"], needed=lambda: st["needed"],
            idle_input=idle, gaming=gaming, full_screen=lambda: st["full"],
            gpu_free=lambda: st["gpu"], clock=lambda: NOW)

    def records(self):
        p = self.tmp / learnlocal.REPLAY_FILE
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]


class RunsTest(Base):
    def test_runs_when_everything_allows(self):
        r = self.runner()
        out = r.try_once()
        self.assertEqual(out["replayed"], 9)
        self.assertEqual(out["agreed"], 6)           # pause yes, Netflix no
        self.assertEqual(out["compared"], 9)
        self.assertEqual(out["reason"], "finished")
        self.assertEqual(self.loader.calls[0], "load")
        self.assertEqual(self.loader.unloads, 1)
        self.assertFalse(self.loader.loaded)
        recs = self.records()
        self.assertEqual(len(recs), 9)
        self.assertTrue(all(x["model"] == "small.gguf" and "local" in x for x in recs))
        self.assertIn("media.pause", r.lane.bstats)  # the counts were refreshed
        self.assertIn("local agreed with Claude 6 times", r.summaries[-1])

    def test_nothing_new_nothing_loaded(self):
        r = self.runner()
        r.try_once()
        calls = list(self.loader.calls)
        self.assertIsNone(r.try_once())               # everything replayed already
        self.assertEqual(self.loader.calls, calls)
        self.assertIn("not worth it", r.reason)

    def test_auto_replay_off(self):
        r = self.runner(auto_replay=False)
        self.assertIsNone(r.try_once())
        self.assertEqual(self.loader.calls, [])

    def test_a_failed_answer_is_kept_and_the_rest_go_on(self):
        def boom(loader, item):
            if len(loader.calls) == 3:
                raise ValueError("bad json")
        r = self.runner(FakeLoader(on_decide=boom))
        out = r.try_once()
        self.assertEqual(out["replayed"], 9)
        self.assertEqual(out["errors"], 1)
        self.assertEqual(sum(1 for x in self.records() if "error" in x), 1)


class BlockedTest(Base):
    def test_each_condition_blocks_before_loading(self):
        cases = [("idle", 300.0, "keyboard or mouse"), ("gaming", True, "game"),
                 ("gaming", RuntimeError("x"), "game"), ("busy", True, "busy"),
                 ("needed", True, "backup brain"), ("full", True, "full-screen"),
                 ("idle", OSError("x"), "keyboard or mouse")]
        for key, value, why in cases:
            with self.subTest(key=key, value=value):
                self.setUp()
                self.state[key] = value
                r = self.runner()
                self.assertIsNone(r.try_once())
                self.assertIn(why, r.reason)
                self.assertEqual(self.loader.calls, [])
                self.assertEqual(self.records(), [])
                self.tearDown()

    def test_not_enough_graphics_memory(self):
        self.state["gpu"] = 2000                      # needs 1000 + 1024
        r = self.runner()
        r.GPU_RETRY_S = 0.0
        self.assertIsNone(r.try_once())
        self.assertIn("graphics memory", r.reason)
        self.assertEqual(self.loader.calls, [])
        self.state["gpu"] = None
        self.assertIsNone(r.try_once())
        self.assertIn("None MB free", r.reason)
        self.assertEqual(self.loader.calls, [])

    def test_a_full_graphics_card_is_asked_once_a_minute(self):
        asked = []
        self.state["gpu"] = 2000
        r = self.runner()
        r.gpu_free = lambda: asked.append(1) or self.state["gpu"]
        with self.assertLogs("jarvis", "INFO") as logs:
            self.assertIsNone(r.try_once())
            self.assertIsNone(r.try_once())           # within the minute: not asked again
        self.assertEqual(len(asked), 1)
        self.assertEqual(sum("not loading" in x for x in logs.output), 1)
        r._gpu_wait_until = 0.0                       # the minute is over
        self.state["gpu"] = 8000
        self.assertEqual(r.try_once()["replayed"], 9)
        self.assertEqual(len(asked), 2)

    def test_already_loaded_needs_no_memory_check(self):
        self.state["gpu"] = 0
        loader = FakeLoader()
        loader.loaded = True                          # the backup is up for a real command
        r = self.runner(loader)
        self.assertEqual(r.try_once()["replayed"], 9)

    def test_worth_it_rules(self):
        # 9 new confirmed; min_new 20: only the day rule can start it.
        r = self.runner(replay_min_new=20, replay_min_new_day=5)
        self.assertIsNotNone(r.try_once())            # never replayed: counts as a day
        shutil.rmtree(self.tmp)
        self.tmp.mkdir()
        make_data(self.tmp)
        recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - 2 * 3600))
        (self.tmp / learnlocal.REPLAY_FILE).write_text(json.dumps(
            {"id": "other", "model": "small.gguf", "t": recent, "local": {"tool": "ignore"}})
            + "\n", encoding="utf-8")
        r = self.runner(replay_min_new=20, replay_min_new_day=5)
        self.assertIsNone(r.try_once())               # 2 h ago and only 9 new
        self.assertIn("not worth it", r.reason)
        old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - 25 * 3600))
        (self.tmp / learnlocal.REPLAY_FILE).write_text(json.dumps(
            {"id": "other", "model": "small.gguf", "t": old, "local": {"tool": "ignore"}})
            + "\n", encoding="utf-8")
        r = self.runner(replay_min_new=20, replay_min_new_day=5)
        self.assertIsNotNone(r.try_once())            # a day later, 5+ new

    def test_no_games_module_means_no_game(self):
        with mock.patch.dict(sys.modules, {"jarvis.games": None}):
            self.assertFalse(idlereplay.default_gaming()())


class StopTest(Base):
    def _stop_on_third(self, key, value, why):
        flipped = {}

        def on_decide(loader, item):
            if len(loader.calls) == 4:                # load + 2 answers before this one
                flipped["at"] = time.monotonic()
                self.state[key] = value
                loader.unloaded.wait(2.0)             # "in flight" until it's unloaded
                flipped["unloaded"] = time.monotonic()
                raise RuntimeError("the server went away")
        r = self.runner(FakeLoader(on_decide=on_decide))
        out = r.try_once()
        self.assertLess(flipped["unloaded"] - flipped["at"], 1.0)
        self.assertEqual(out["replayed"], 2)
        self.assertEqual(len(self.records()), 2)      # the cut-off answer isn't kept
        self.assertIn(why, out["reason"])
        self.assertFalse(self.loader.loaded)
        self.assertIn(why, r.summaries[-1])
        return r

    def test_he_touches_the_mouse(self):
        self._stop_on_third("idle", 0.4, "keyboard or mouse")

    def test_a_game_starts(self):
        self._stop_on_third("gaming", True, "game")

    def test_hey_jarvis_wakes(self):
        self._stop_on_third("busy", True, "busy")

    def test_backup_needed_for_a_real_command(self):
        self._stop_on_third("needed", True, "backup brain")

    def test_carries_on_next_idle_period(self):
        r = self._stop_on_third("idle", 0.4, "keyboard or mouse")
        self.state["idle"] = 900.0
        self.loader.on_decide = None
        out = r.try_once()
        self.assertEqual(out["replayed"], 7)          # the 2 done before are skipped
        ids = [x["id"] for x in self.records()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 9)

    def test_the_loader_says_a_command_needs_it(self):
        # jarvis.brain.BackupBusy (by name): stop, not an error, nothing kept for it.
        BackupBusy = type("BackupBusy", (RuntimeError,), {})

        def on_decide(loader, item):
            if len(loader.calls) == 4:                 # load + 2 answers before this one
                raise BackupBusy("a command needs the backup brain")
        r = self.runner(FakeLoader(on_decide=on_decide), replay_watch_s=60.0)
        out = r.try_once()
        self.assertEqual((out["replayed"], out["errors"]), (2, 0))
        self.assertEqual(out["reason"], "the backup brain is needed")
        self.assertFalse(any("error" in x for x in self.records()))
        self.assertEqual(self.loader.unloads, 1)

    def test_a_game_while_it_loads(self):
        GameRunning = type("GameRunning", (RuntimeError,), {})

        def during_load(loader):
            raise GameRunning("a game is running (cs2.exe)")
        r = self.runner(FakeLoader(during_load=during_load), replay_watch_s=60.0)
        with self.assertNoLogs("jarvis", "ERROR"):
            out = r.try_once()
        self.assertEqual((out["replayed"], out["reason"]), (0, "a game is running"))
        self.assertEqual(self.records(), [])

    def test_stop_while_loading(self):
        def during_load(loader):
            self.state["busy"] = True
            loader.unloaded.wait(2.0)
        r = self.runner(FakeLoader(during_load=during_load))
        out = r.try_once()
        self.assertEqual(out["replayed"], 0)
        self.assertIn("busy", out["reason"])
        self.assertEqual(self.records(), [])
        self.assertTrue(self.loader.unloaded.is_set())

    def test_thread_starts_and_stops(self):
        self.state["idle"] = 1.0                      # never idle: it only looks
        r = self.runner()
        r.start()
        time.sleep(0.05)
        t = time.monotonic()
        r.stop(wait=2.0)
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertFalse(r._thread.is_alive())
        self.assertEqual(self.loader.calls, [])


class LoaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_loader_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_own_server_loader(self):
        model = self.tmp / "backup.gguf"
        model.write_bytes(b"\0" * (4 * 1024 * 1024))
        started, stopped = threading.Event(), threading.Event()

        class FakeBrain:
            def __init__(self, cfg):
                FakeBrain.cfg = cfg

            def start(self):
                started.set()

            def decide(self, text, memory, **kw):
                FakeBrain.kw = kw
                return "media", {"action": "pause"}

            def stop(self):
                stopped.set()

        cfg = {"model_path": "models/main.gguf", "backup_model_path": str(model),
               "port": 8775, "server_exe": "x", "context": 4096}
        ld = idlereplay.OwnServerLoader(lambda: cfg, port=8777, brain_cls=FakeBrain)
        self.assertEqual(ld.model_name(), "backup.gguf")
        self.assertEqual(ld.need_mb(), int(4 * 1.25 + 300))
        ld.load()
        self.assertTrue(started.is_set() and ld.is_loaded())
        self.assertEqual(FakeBrain.cfg["port"], 8777)             # never Jarvis's port
        self.assertEqual(FakeBrain.cfg["model_path"], str(model))
        item = learnlocal.Item(id="1", t="2026-11-17 21:00:00", label="confirmed",
                               strength=2, evidence=[], heard="Pause the video.",
                               heard_2="", heard_hi="", hearings={}, audio=None, context="",
                               sig="", tool="media", args=PAUSE, category="media.pause",
                               key="pausethevideo", local=None, claude=None,
                               decided_by="claude", unsure=False, answering=False,
                               raw_context=YT)
        self.assertEqual(ld.decide(item), ("media", {"action": "pause"}))
        self.assertEqual(FakeBrain.kw["context"], YT)
        self.assertIsNone(FakeBrain.kw["alt"])
        ld.unload()
        self.assertTrue(stopped.is_set())
        self.assertFalse(ld.is_loaded())
        ld.unload()                                   # twice is fine
        with self.assertRaises(RuntimeError):
            ld.decide(item)

    def test_the_backup_brains_model_and_layout(self):
        # The on-demand backup's key is backup_model (2026-11-18): the script must replay
        # through that model, laid out like the backup, or its answers count for another.
        model = self.tmp / "Qwen3-4B.gguf"
        model.write_bytes(b"\0" * (2 * 1024 * 1024))
        seen = {}

        class FakeBrain:
            def __init__(self, cfg):
                seen.update(cfg)

            def start(self):
                pass

            def stop(self):
                pass
        cfg = {"model_path": "models/Qwen3.5-9B.gguf", "backup_model": str(model),
               "backup_gpu_layers": 20, "backup_kv_type": "q8_0", "backup_args": ["-x"],
               "port": 8775, "context": 8192}
        ld = idlereplay.OwnServerLoader(lambda: cfg, port=8777, brain_cls=FakeBrain)
        self.assertEqual(ld.model_name(), "Qwen3-4B.gguf")
        ld.load()
        self.assertEqual((seen["model_path"], seen["port"], seen["gpu_layers"]),
                         (str(model), 8777, 20))
        self.assertIn("q8_0", seen["extra_args"])
        ld.unload()

    def test_model_path_without_a_backup_key(self):
        ld = idlereplay.OwnServerLoader(lambda: {"model_path": "models/Qwen3-4B.gguf"})
        self.assertEqual(ld.model_name(), "Qwen3-4B.gguf")
        self.assertEqual(ld.need_mb(), 6000)          # file not found: err on the safe side

    def test_callback_loader(self):
        seen = {}
        ld = idlereplay.CallbackLoader(
            load=lambda: seen.setdefault("load", True),
            decide=lambda text, **kw: (seen.update(text=text, **kw) or ("ignore", {})),
            unload=lambda: seen.setdefault("unload", True), model_name=lambda: "b.gguf",
            need_mb=lambda: 3000, is_loaded=lambda: False)
        item = mock.Mock(heard="Okay.", raw_context="ctx", heard_2="Okay", answering=False,
                         heard_hi="")
        ld.load()
        self.assertEqual(ld.decide(item), ("ignore", {}))
        ld.unload()
        self.assertEqual((seen["text"], seen["context"], seen["alt"], seen["hindi"]),
                         ("Okay.", "ctx", "Okay", None))
        self.assertTrue(seen["load"] and seen["unload"])
        self.assertEqual((ld.model_name(), ld.need_mb(), ld.is_loaded()), ("b.gguf", 3000, False))


class RealWindowsCallsTest(unittest.TestCase):
    """Read-only calls, run for real so a wrong ctypes signature shows here."""

    def test_idle_input_seconds(self):
        v = idlereplay.idle_input_seconds()
        self.assertIsInstance(v, float)
        self.assertGreaterEqual(v, 0.0)

    def test_foreground_full_screen(self):
        self.assertIsInstance(idlereplay.foreground_full_screen(), bool)


if __name__ == "__main__":
    unittest.main()
