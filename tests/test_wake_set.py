"""The wake-word set from his real use (scripts/build_wake_set.py) and the bad-mic
periods every retrain leaves out (jarvis.wake_train.bad_periods / drop_bad_live).

Made-up log rows and tiny made-up clips in temp folders only: nothing here reads data/,
the real voice log or the live wake model, trains a model or touches a device."""
import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from jarvis import wake_train
from jarvis.testaudio import read_wav, write_wav

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("build_wake_set",
                                               ROOT / "scripts" / "build_wake_set.py")
bws = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bws)


def row(cid, heard="Play Netflix.", stock=0.4, personal=0.99, voice=0.7, strong=True,
        echo="voice", dropped=None, after=None, wake_heard=None, follow=False, gain=2.0,
        aec=False, **hearings):
    r = {"id": cid, "t": cid, "after": after, "heard": heard, "dropped": dropped,
         "follow_up": follow, "gain": gain, "echo_cancelled": aec,
         "scribe": hearings.get("scribe", heard), "whisper": hearings.get("whisper", heard),
         "parakeet": hearings.get("parakeet", heard), "streaming": ""}
    if not follow:
        r["wake"] = {"stock": stock, "personal": personal, "voice": voice, "echo": echo,
                     "strong": strong, "unsure": False, "wake_heard": wake_heard}
    return r


def cmd(cid, tool="media", outcome="done", **args):
    return {"audio": cid, "tool": tool, "args": args, "outcome": outcome}


class Labels(unittest.TestCase):
    def test_a_carried_out_strong_wake_is_real(self):
        self.assertEqual(bws.label_wake(row("20261121-100000-001"), cmd("x"), [], False)[0],
                         "pos")

    def test_not_sure_it_was_him_is_left_out(self):
        r = row("20261121-100000-001", strong=False, wake_heard=None,
                whisper="Play net flicks", parakeet="Pay attention")
        r["scribe"] = ""
        self.assertIsNone(bws.label_wake(r, cmd("x"), [], False)[0])

    def test_the_wake_check_hearing_jarvis_makes_it_sure(self):
        r = row("20261121-100000-001", strong=False, wake_heard="scribe: Hey, Jarvis.")
        self.assertEqual(bws.label_wake(r, cmd("x"), [], False), ("pos", "carried out; the "
                                                                   "wake check heard Jarvis"))

    def test_the_pcs_own_sound_or_an_undone_action_is_never_real(self):
        self.assertIsNone(bws.label_wake(row("20261121-100000-001", echo="echo"),
                                         cmd("x"), [], False)[0])
        self.assertIsNone(bws.label_wake(
            row("20261121-100000-001"), cmd("x"),
            ["he paused what it had just started (4 s later)"], False)[0])

    def test_an_answer_needs_a_sure_wake(self):
        r = row("20261121-100000-001", strong=False, heard="Amen.")
        self.assertIsNone(bws.label_wake(r, cmd("x", tool="answer", outcome="answered: hi"),
                                         [], False)[0])

    def test_false_wakes(self):
        r = row("20261121-100000-001", heard="Thanks.", dropped="the wake clip has no "
                "Hey Jarvis", wake_heard="whisper: Sure, sure.", strong=False)
        self.assertEqual(bws.label_wake(r, None, [], False)[0], "neg")
        r = row("20261121-100000-002", heard="Yeah.")
        self.assertEqual(bws.label_wake(r, cmd("x", tool="ignore", outcome="ignored"), [],
                                        False)[0], "neg")

    def test_a_false_wake_with_any_sign_of_jarvis_is_left_out(self):
        drop = "the wake clip has no Hey Jarvis"
        for r in (row("20261121-100000-001", heard="Jarvis.", dropped=drop),
                  row("20261121-100000-001", heard="So,", dropped=drop,
                      wake_heard="whisper: Hey, Travis."),
                  row("20261121-100000-001", heard="Okay.", dropped=drop,
                      wake_heard="scribe: यह मेरा जार्विस है"),
                  row("20261121-100000-001", heard="So,", dropped=drop,
                      wake_heard="whisper: Thanks. Hey there")):
            self.assertIsNone(bws.label_wake(r, None, [], False)[0], r)

    def test_an_ignored_request_or_a_retried_one_is_not_a_false_wake(self):
        ign = cmd("x", tool="ignore", outcome="ignored")
        r = row("20261121-100000-001", heard="Close the tab on Brave.")
        self.assertIsNone(bws.label_wake(r, ign, [], False)[0])
        r = row("20261121-100000-001", heard="Yeah.")
        self.assertIsNone(bws.label_wake(r, ign, [], True)[0])          # tried again
        r = row("20261121-100000-002", heard="Yeah.", after="20261121-100000-001")
        self.assertIsNone(bws.label_wake(r, ign, [], False)[0])

    def test_follow_ups_and_nothing_heard_have_no_wake_label(self):
        self.assertIsNone(bws.label_wake(row("20261121-100000-001", follow=True), cmd("x"),
                                         [], False)[0])
        self.assertIsNone(bws.label_wake(row("20261121-100000-001", heard="",
                                             dropped="nothing heard"), None, [], False)[0])

    def test_talk(self):
        self.assertTrue(bws.label_talk(row("20261121-100000-001"))[0])
        self.assertFalse(bws.label_talk(row("20261121-100000-001", heard="Jarvis."))[0])
        self.assertFalse(bws.label_talk(row("20261121-100000-001", whisper="Hey Chavis"))[0])
        self.assertFalse(bws.label_talk(row(
            "20261121-100000-001", dropped="a second Hey Jarvis started over"))[0])
        r = row("20261121-100000-001", heard="")
        r.update(scribe="", whisper="", parakeet="")
        self.assertFalse(bws.label_talk(r)[0])


class Plan(unittest.TestCase):
    def test_the_broken_mic_period_is_left_out(self):
        rows = [row("20261120-170000-001"), row("20261120-180100-001"),
                row("20261120-163659-001")]
        cmds = [cmd(r["id"]) for r in rows]
        ids = {it["id"] for it in bws.plan(rows, cmds, [])}
        self.assertEqual(ids, {"20261120-180100-001", "20261120-163659-001"})

    def test_items_and_files(self):
        rows = [row("20261121-100000-001"),
                row("20261121-100100-002", heard="Yeah.", dropped="the wake clip has no "
                    "Hey Jarvis", wake_heard="whisper: Yeah.")]
        items = bws.plan(rows, [cmd("20261121-100000-001")], [])
        kinds = sorted((it["kind"], it["src"]) for it in items)
        self.assertEqual(kinds, [
            ("neg", "20261121/20261121-100100-002_wake.wav"),
            ("pos", "20261121/20261121-100000-001_wake.wav"),
            ("talk", "20261121/20261121-100000-001.wav"),
            ("talk", "20261121/20261121-100100-002.wav")])
        self.assertEqual({bws.file_name(it) for it in items},
                         {"neg_live_20261121-100100-002.wav", "pos_live_20261121-100000-001.wav",
                          "neg_talk_20261121-100000-001.wav", "neg_talk_20261121-100100-002.wav"})

    def test_written_set_talk_at_mic_level_and_old_clips_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            voice, out = Path(tmp) / "voice_log", Path(tmp) / "wake_train"
            (voice / "20261121").mkdir(parents=True)
            out.mkdir()
            rng = np.random.default_rng(0)
            clip = (rng.standard_normal(16000) * 0.2).astype(np.float32)
            write_wav(voice / "20261121" / "20261121-100000-001_wake.wav", clip)
            write_wav(voice / "20261121" / "20261121-100000-001.wav", clip)
            write_wav(out / "pos_live_20261120-090000-001.wav", clip)   # no longer planned
            write_wav(out / "pos_01.wav", clip)                         # his own: kept
            items = bws.plan([row("20261121-100000-001", gain=2.0)],
                             [cmd("20261121-100000-001")], [])
            res = bws.write_set(items, voice, out)
            self.assertEqual((res["pos"], res["talk"], res["removed"]), (1, 1, 1))
            names = sorted(f.name for f in out.glob("*.wav"))
            self.assertEqual(names, ["neg_talk_20261121-100000-001.wav",
                                     "pos_01.wav", "pos_live_20261121-100000-001.wav"])
            talk = read_wav(out / "neg_talk_20261121-100000-001.wav")
            self.assertAlmostEqual(float(np.abs(talk).max()),
                                   float(np.abs(clip).max()) / 2, places=3)
            man = json.loads((out / "live_set.json").read_text(encoding="utf-8"))
            self.assertEqual(len(man["clips"]), 2)
            ex = json.loads((out / "exclude.json").read_text(encoding="utf-8"))
            self.assertEqual(ex["periods"][0]["from"], "2026-11-20 16:37:00")
            self.assertEqual(len(wake_train.bad_periods(out / "exclude.json")), 1)


class Park(unittest.TestCase):
    def test_parked_clips_leave_the_training_folder_and_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, to = Path(tmp) / "wake_train", Path(tmp) / "parked"
            out.mkdir()
            clip = np.zeros(8000, np.float32)
            items = [{"id": "20261121-100000-001", "kind": "pos"},
                     {"id": "20261121-100000-001", "kind": "talk"},
                     {"id": "20261121-100100-002", "kind": "neg"}]
            for it in items:
                it["file"] = bws.file_name(it)
                write_wav(out / it["file"], clip)
            write_wav(out / "neg_01.wav", clip)
            (out / bws.MANIFEST).write_text(json.dumps({"built": "x", "clips": items}),
                                            encoding="utf-8")
            self.assertEqual(bws.park(items, ("talk",), out, to), 1)
            self.assertEqual(sorted(f.name for f in out.glob("*.wav")),
                             ["neg_01.wav", "neg_live_20261121-100100-002.wav",
                              "pos_live_20261121-100000-001.wav"])
            self.assertEqual([f.name for f in to.glob("*.wav")],
                             ["neg_talk_20261121-100000-001.wav"])
            man = json.loads((out / bws.MANIFEST).read_text(encoding="utf-8"))
            self.assertEqual([c["kind"] for c in man["clips"]], ["pos", "neg"])
            self.assertEqual([c["kind"] for c in man["parked"]], ["talk"])


class Compare(unittest.TestCase):
    def test_folds_keep_an_hour_together(self):
        a = "20261121-100000-001"
        hour = int(bws.id_time(a) // 3600)
        for m in range(0, 60, 7):
            b = f"20261121-10{m:02d}00-002"
            if int(bws.id_time(b) // 3600) == hour:      # same clock hour (any time zone)
                self.assertEqual(bws.fold_of(a), bws.fold_of(b))
        self.assertEqual({bws.fold_of(f"20261121-{h:02d}0000-001") for h in range(6)},
                         {0, 1, 2})
        self.assertEqual(bws.fold_of(a), bws.fold_of(a))

    def test_better_needs_no_loss_and_one_gain(self):
        old = {"pos": 50, "pos_n": 60, "neg": 4, "talk": 1}
        self.assertTrue(bws.better(old, {"pos": 52, "pos_n": 60, "neg": 4, "talk": 1})[0])
        self.assertTrue(bws.better(old, {"pos": 50, "pos_n": 60, "neg": 2, "talk": 1})[0])
        self.assertFalse(bws.better(old, {"pos": 49, "pos_n": 60, "neg": 0, "talk": 0})[0])
        self.assertFalse(bws.better(old, {"pos": 55, "pos_n": 60, "neg": 5, "talk": 1})[0])
        self.assertFalse(bws.better(old, dict(old))[0])
        # one more wake caught is within the noise when a margin of 2 is asked
        self.assertFalse(bws.better(old, {"pos": 51, "pos_n": 60, "neg": 4, "talk": 1},
                                    margin=2)[0])
        self.assertTrue(bws.better(old, {"pos": 50, "pos_n": 60, "neg": 2, "talk": 1},
                                   margin=2)[0])

    def test_apply_adds_up_the_compare_runs_made_on_this_set(self):
        def rep(when, fold, was, new):
            keys = ("pos", "pos_n", "neg", "talk")
            return {"when": when, "held_out_fold": fold,
                    "without_real": dict(zip(keys, was)), "with_real": dict(zip(keys, new))}
        man = {"built": "2026-11-21 14:00:00"}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertFalse(bws.compared(man, d)[0])
            # an old run (before the set was built) doesn't count
            (d / "compare_20261121-130000.json").write_text(json.dumps(
                rep("20261121-130000", 2, (10, 20, 5, 5), (20, 20, 0, 0))), encoding="utf-8")
            self.assertFalse(bws.compared(man, d)[0])
            (d / "compare_20261121-140500.json").write_text(json.dumps(
                rep("20261121-140500", 2, (50, 60, 1, 1), (52, 60, 2, 1))), encoding="utf-8")
            self.assertFalse(bws.compared(man, d)[0])         # one more false wake
            (d / "compare_20261121-150000.json").write_text(json.dumps(
                rep("20261121-150000", 0, (90, 100, 3, 2), (93, 100, 1, 2))), encoding="utf-8")
            ok, why, used = bws.compared(man, d)
            self.assertTrue(ok, why)                          # added up: 145 vs 140, 6 vs 7
            self.assertEqual(len(used), 2)
            # more false wakes in calibrate's own held-out live windows: not applied
            r = json.loads((d / "compare_20261121-150000.json").read_text(encoding="utf-8"))
            r.update(calibrate_without={"false_wakes_live": 7},
                     calibrate_with={"false_wakes_live": 11})
            (d / "compare_20261121-150000.json").write_text(json.dumps(r), encoding="utf-8")
            r = json.loads((d / "compare_20261121-140500.json").read_text(encoding="utf-8"))
            r.update(calibrate_without={"false_wakes_live": 7},
                     calibrate_with={"false_wakes_live": 7})
            (d / "compare_20261121-140500.json").write_text(json.dumps(r), encoding="utf-8")
            ok, why, _ = bws.compared(man, d)
            self.assertFalse(ok)
            self.assertIn("real-use talk windows (18 vs 14)", why)
            # a run with other kinds of clips is another recipe
            self.assertFalse(bws.compared(man, d, kinds=("pos", "neg"))[0])
            self.assertEqual(bws.compared(man, d, kinds=("pos", "neg"))[1],
                             "no --compare run on this set")
            # a newer run of the same fold replaces the older one
            (d / "compare_20261121-160000.json").write_text(json.dumps(
                rep("20261121-160000", 0, (90, 100, 1, 2), (80, 100, 1, 2))), encoding="utf-8")
            self.assertFalse(bws.compared(man, d)[0])

    def test_live_windows_near_held_out_clips_are_left_out(self):
        t = np.array([1000.0, 1100.0, 1300.0, 5000.0])
        live = {"neg": np.zeros((4, 3), np.float16), "neg_stock": np.zeros(4, np.float32),
                "neg_s6": np.zeros(4, np.float32), "neg_t": t,
                "pos": np.zeros((1, 3), np.float16), "pos_stock": np.zeros(1, np.float32),
                "pos_s6": np.zeros(1, np.float32), "pos_t": np.array([1250.0]),
                "idle_s": 10.0}
        out = bws.live_without(live, [1200.0], margin=120.0)
        self.assertEqual(out["neg_t"].tolist(), [1000.0, 5000.0])
        self.assertEqual(len(out["pos_t"]), 0)
        self.assertEqual(out["idle_s"], 10.0)
        self.assertIs(bws.live_without(live, []), live)


class Acceptable(unittest.TestCase):
    OLD = {"threshold": 0.9, "caught": 87, "held_out": 108, "false_wakes_talk": 0,
           "live_caught": 147, "live_wakes": 190}

    def test_a_retrain_that_loses_his_real_use_wakes_is_not_kept(self):
        new = {"threshold": 0.999, "caught": 267, "held_out": 323, "false_wakes_talk": 1,
               "live_caught": 65, "live_wakes": 159}
        ok, why = wake_train._acceptable(new, self.OLD)
        self.assertFalse(ok)
        self.assertIn("real-use wakes", why)

    def test_as_good_is_kept_and_old_reports_still_work(self):
        new = {"threshold": 0.9, "caught": 92, "held_out": 108, "false_wakes_talk": 0,
               "live_caught": 120, "live_wakes": 159}
        self.assertTrue(wake_train._acceptable(new, self.OLD)[0])
        old = {k: v for k, v in self.OLD.items() if not k.startswith("live")}
        self.assertTrue(wake_train._acceptable(dict(new, live_caught=1), old)[0])
        self.assertFalse(wake_train._acceptable(dict(new, caught=70), self.OLD)[0])


class BadPeriods(unittest.TestCase):
    def test_missing_or_broken_file_means_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "exclude.json"
            self.assertEqual(wake_train.bad_periods(p), [])
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(wake_train.bad_periods(p), [])
            p.write_text(json.dumps({"periods": [{"from": "x"}]}), encoding="utf-8")
            self.assertEqual(wake_train.bad_periods(p), [])

    def test_live_windows_from_a_bad_period_are_dropped(self):
        a = time.mktime(time.strptime("2026-11-20 16:37:00", "%Y-%m-%d %H:%M:%S"))
        b = time.mktime(time.strptime("2026-11-20 18:01:00", "%Y-%m-%d %H:%M:%S"))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "exclude.json"
            p.write_text(json.dumps({"periods": [{"from": "2026-11-20 16:37:00",
                                                  "to": "2026-11-20 18:01:00"}]}),
                         encoding="utf-8")
            spans = wake_train.bad_periods(p)
        self.assertEqual(spans, [(a, b)])
        t = np.array([a - 1, a, b - 1, b])
        live = {"neg": np.arange(8, dtype=np.float16).reshape(4, 2),
                "neg_stock": np.zeros(4, np.float32), "neg_s6": np.zeros(4, np.float32),
                "neg_t": t, "pos": np.zeros((2, 2), np.float16),
                "pos_stock": np.zeros(2, np.float32), "pos_s6": np.zeros(2, np.float32),
                "pos_t": np.array([a + 5, b + 5]), "idle_s": 3.0}
        out = wake_train.drop_bad_live(live, spans)
        self.assertEqual(out["neg_t"].tolist(), [a - 1, b])
        self.assertEqual(out["neg"].tolist(), [[0, 1], [6, 7]])
        self.assertEqual(out["pos_t"].tolist(), [b + 5])
        self.assertIs(wake_train.drop_bad_live(live, []), live)


if __name__ == "__main__":
    unittest.main()
