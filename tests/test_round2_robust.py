"""Round 2 audit fixes (2026-12-03): data files of the wrong shape, a broken character, odd ledger lines.

Built from the hunters' repros. Every test uses temp files and puts the module's globals back."""
import datetime as dt
import json
import math
import tempfile
import time
import unittest
from pathlib import Path

from jarvis import guardian, routines, spend, tg_buttons, timers, typer
from jarvis.memory import Memory


def _tmp(text: str) -> Path:
    f = Path(tempfile.mkdtemp()) / "x.json"
    f.write_text(text, encoding="utf-8")
    return f


class WrongShapeStateFiles(unittest.TestCase):
    def _load(self, mod, text):
        old = mod.FILE
        mod.FILE = _tmp(text)
        try:
            if mod is timers:
                timers._timers.clear(); timers._pending.clear()
            mod._load()
        finally:
            mod.FILE = old
            if mod is timers:
                timers._timers.clear(); timers._pending.clear()

    def test_timers_odd_files_load(self):
        for text in ("[]", "null", "5", '{"pending": 5}', '{"timers": "x"}',
                     json.dumps({"pending": [{"text": "hi", "end": "soon"}]}), '{"pending": [{"text":"x","end":"abc"}]}'):
            with self.subTest(text=text):
                self._load(timers, text)

    def test_timers_not_finite_is_skipped(self):
        old = timers.FILE
        timers.FILE = _tmp('{"timers": [{"id": 1, "start": 0, "end": NaN}, {"id": 2, "start": 0, "end": 1e999}]}')
        try:
            timers._timers.clear(); timers._pending.clear()
            timers._load()
            self.assertTrue(all(math.isfinite(t["end"]) for t in timers._timers))
        finally:
            timers.FILE = old
            timers._timers.clear(); timers._pending.clear()

    def test_routines_odd_files_load(self):
        for text in ("[]", "null", '{"routines": [1]}', json.dumps({"routines": {"a": "oops"}})):
            with self.subTest(text=text):
                self._load(routines, text)


class BrokenCharacterInMemory(unittest.TestCase):
    def test_one_surrogate_does_not_stop_later_saves(self):
        p = Path(tempfile.mkdtemp()) / "memory.json"
        m = Memory(p)
        m.remember("facts", "my cat is \ud800 called Tom")
        m.remember("facts", "my sister's name is Asha")
        self.assertIn("Asha", p.read_text(encoding="utf-8"))

    def test_plain_text_is_saved_as_it_was(self):
        p = Path(tempfile.mkdtemp()) / "memory.json"
        m = Memory(p)
        m.remember("facts", "Seedhe Maut सीधे मौत")
        self.assertIn("सीधे", p.read_text(encoding="utf-8"))


class GuardianOddState(unittest.TestCase):
    def test_answers_on_any_shape(self):
        class Resp:
            status_code = 200
            def __init__(self, d): self._d = d
            def json(self): return self._d
        now = dt.datetime.now().astimezone()
        old_get, old_on = guardian._get, guardian._on
        guardian._on = True
        try:
            for st in ({}, {"tasks": None}, {"tasks": "x"}, {"tasks": [None, 1, "a"]}, {"events": [None]},
                       {"tasks": [{"title": None, "due": 5}]}, [], "x", 5, None):
                guardian._get = lambda url, params=None, timeout=None, st=st: Resp(st)
                for kind in ("next", "today"):
                    with self.subTest(shape=repr(st)[:40], kind=kind):
                        self.assertIsInstance(guardian.answer(kind, now), str)
        finally:
            guardian._get, guardian._on = old_get, old_on


class HabitsDeepLogLine(unittest.TestCase):
    def test_deep_args_line_is_skipped(self):
        deep = "-" * 100000 + "1"
        line = "2026-12-01 10:00:00,000 INFO telegram 'next' -> media {'action': %s}\n" % deep
        tg_buttons.telegram_rows([line])


class SpendLedgerOddLines(unittest.TestCase):
    def test_odd_lines_are_skipped(self):
        d = Path(tempfile.mkdtemp())
        led = d / "spend.jsonl"
        now = time.time()
        good = {"ts": now, "api": "claude", "model": "m", "units": {"in": 1}, "usd": 0.01, "purpose": "p"}
        lines = [dict(good, units="x"), dict(good, usd=float("nan")), dict(good, usd=float("inf")), good]
        led.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        old = spend.LEDGER
        spend.LEDGER = led
        try:
            rows = spend.read_ledger()
            self.assertTrue(all(math.isfinite(r["usd"]) and isinstance(r["units"], dict) for r in rows))
            text = spend.report()
            self.assertNotIn("nan", str(text).lower())
        finally:
            spend.LEDGER = old


class TyperLongToken(unittest.TestCase):
    def test_spoken_punctuation_one_long_token_is_fast(self):
        t0 = time.perf_counter()
        typer.spoken_punctuation("x" * 24000)
        self.assertLess(time.perf_counter() - t0, 3.0)   # was about 55 s

    def test_spoken_punctuation_unchanged(self):
        self.assertEqual(typer.spoken_punctuation("how are you question mark"), "how are you?")


if __name__ == "__main__":
    unittest.main()
