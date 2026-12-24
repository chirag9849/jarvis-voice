"""The spend ledger, out-of-credit pauses and the tracker (design note: "I get
a notification when it ends ... use ... my local model ... then I can go and refill it
and ask it to continue ... give me a tracker ... how much we have spent ... in the last
whatever number of days or last whatever number of commands on each API").

Offline and deterministic: temp files only (never data/), fake HTTP answers, fake Claude
clients, fixed clocks, a fake notification (never a real one on his screen)."""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import commands, credit, scribe, spend


# No test here may open a real ElevenLabs socket (review 2026-11-18): the real connector is
# replaced for the whole module, and its use fails the module.
_NO_SOCKET = mock.patch.object(scribe, "ws_connect",
                               side_effect=AssertionError("a test tried a real socket"))


def setUpModule():
    _NO_SOCKET.start()


def tearDownModule():
    used = _NO_SOCKET.target.ws_connect.called
    _NO_SOCKET.stop()
    if used:
        raise AssertionError("a test called the real scribe.ws_connect")

ROOT = Path(__file__).resolve().parent.parent
NOW = time.mktime((2026, 11, 18, 12, 0, 0, 0, 0, -1))      # a Wednesday, local noon


def usage(i=1000, cached=10000, written=0, out=100, **more):
    return SimpleNamespace(input_tokens=i, cache_read_input_tokens=cached,
                           cache_creation_input_tokens=written, output_tokens=out, **more)


class Base(unittest.TestCase):
    """spend on, with temp files and a fake notification; credit on a temp file."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.toasts = []
        p = mock.patch.object(credit, "FILE", self.dir / "credit.json")
        p.start()
        self.addCleanup(p.stop)
        for name in ("LEDGER", "STATE", "COMMAND_LOG"):
            q = mock.patch.object(spend, name, getattr(spend, name))  # restored after
            q.start()
            self.addCleanup(q.stop)
        self.enable()
        self.addCleanup(spend.disable)

    def enable(self):
        spend.enable({"usd_to_inr": 88}, ledger=self.dir / "spend.jsonl",
                     state=self.dir / "spend_state.json",
                     command_log=self.dir / "command_log.jsonl",
                     notify=lambda *a: self.toasts.append(a))

    def lines(self):
        return spend.read_ledger(self.dir / "spend.jsonl")


# ---- prices -------------------------------------------------------------------------------

class PricesTest(unittest.TestCase):
    def test_haiku_at_its_documented_prices(self):
        # 1000 in, 10000 cache read, 100 out: 0.1 + 0.1 + 0.05 per million = $0.00025
        u = spend.claude_units(usage())
        self.assertAlmostEqual(spend.claude_cost(u, "claude-haiku-5-5"), 0.00025)
        self.assertAlmostEqual(credit.cost(usage()), 0.00025)     # credit's default: Haiku
        # cache writes (5 minutes) 1.25x the input rate (a prompt under 100K tokens)
        self.assertAlmostEqual(spend.claude_cost({"cache_write": 100_000},
                                                 "claude-haiku-5-5"), 0.0125)

    def test_sonnet_is_priced_as_sonnet(self):
        u = spend.claude_units(usage(i=1_000_000, cached=1_000_000, written=1_000_000,
                                     out=1_000_000))
        self.assertAlmostEqual(spend.claude_cost(u, "claude-sonnet-5-5"),
                               2.00 + 0.10 + 2.50 + 10.00)
        self.assertAlmostEqual(credit.cost(usage(i=1_000_000, cached=0, out=0),
                                           "claude-sonnet-5-5"), 2.00)

    def test_haiku_long_prompts_use_the_second_rate_card(self):
        short = {"in": 100_000, "out": 1000}
        long_ = {"in": 100_001, "out": 1000}
        self.assertAlmostEqual(spend.claude_cost(short, "claude-haiku-5-5"),
                               (100_000 * 0.10 + 1000 * 0.50) / 1e6)
        self.assertAlmostEqual(spend.claude_cost(long_, "claude-haiku-5-5"),
                               (100_001 * 0.50 + 1000 * 2.50) / 1e6)
        # cache reads count toward the prompt length
        mixed = {"in": 1000, "cache_read": 99_500, "out": 10}
        self.assertAlmostEqual(spend.claude_cost(mixed, "claude-haiku-5-5"),
                               (1000 * 0.50 + 99_500 * 0.05 + 10 * 2.50) / 1e6)

    def test_one_hour_cache_writes_are_split_out(self):
        u = usage(i=0, cached=0, written=3000, out=0,
                  cache_creation=SimpleNamespace(ephemeral_5m_input_tokens=1000,
                                                 ephemeral_1h_input_tokens=2000))
        units = spend.claude_units(u)
        self.assertEqual(units["cache_write"], 1000)
        self.assertEqual(units["cache_write_1h"], 2000)
        self.assertAlmostEqual(spend.claude_cost(units, "claude-sonnet-5-5"),
                               (1000 * 2.50 + 2000 * 4.00) / 1e6)

    def test_usage_as_a_dict_and_bad_values(self):
        u = spend.claude_units({"input_tokens": 10, "output_tokens": None,
                                "cache_read_input_tokens": "x"})
        self.assertEqual(u, {"in": 10, "out": 0, "cache_read": 0, "cache_write": 0})

    def test_unknown_and_dated_model_ids(self):
        self.assertEqual(spend.claude_price("claude-haiku-5-5-20261101")[0], "claude-haiku-5-5")
        with self.assertLogs("jarvis", "WARNING"):
            self.assertEqual(spend.claude_price("claude-sonnet-9")[0], "claude-sonnet-5-6")
        self.assertEqual(spend.claude_price("claude-opus-7")[0], "claude-opus-5-6")
        self.assertEqual(spend.claude_price(None)[0], "claude-haiku-5-5")

    def test_each_release_has_its_own_row_at_the_same_price(self):
        for fam in ("claude-sonnet-5-", "claude-opus-5-"):
            for v in ("5", "6"):
                self.assertEqual(spend.claude_price(fam + v)[0], fam + v)
                self.assertEqual(spend.claude_price(fam + v + "-20261220")[0], fam + v)
            self.assertEqual(spend.CLAUDE_PRICES[fam + "5"], spend.CLAUDE_PRICES[fam + "6"])

    def test_scribe_per_hour_plus_keyterms(self):
        self.assertAlmostEqual(spend.scribe_cost(3600, "scribe_v3"), 0.20)
        self.assertAlmostEqual(spend.scribe_cost(3600, "scribe_v3", keyterms=12), 0.25)
        self.assertAlmostEqual(spend.scribe_cost(3.0, "scribe_v3", 12), 3 * 0.25 / 3600)
        # over 100 keyterms: at least 20 s billed
        self.assertAlmostEqual(spend.scribe_cost(3.0, "scribe_v3", 150), 20 * 0.25 / 3600)
        self.assertEqual(spend.scribe_cost(-1, "scribe_v3"), 0.0)

    def test_one_price_table(self):
        # credit, the screen agent and the eyes all price from spend.CLAUDE_PRICES
        # (review 2026-11-18: four copies of the Haiku prices).
        from jarvis import agent
        self.assertFalse(hasattr(credit, "PRICE"))
        self.assertFalse(hasattr(agent, "PRICES"))
        u = usage()
        for model in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-sonnet-5-6"):
            self.assertAlmostEqual(credit.cost(u, model),
                                   spend.claude_cost(spend.claude_units(u), model))


# ---- the ledger ---------------------------------------------------------------------------

class LedgerTest(Base):
    def test_off_writes_nothing_and_pauses_nothing(self):
        spend.disable()
        credit.charge(usage(), model="claude-sonnet-5-5")
        self.assertIsNone(spend.record("elevenlabs", "scribe_v3", {"seconds": 1}, 0.1, "x"))
        self.assertFalse(spend.pause("anthropic"))
        self.assertFalse(spend.paused("anthropic"))
        self.assertEqual(spend.take_notices(), [])
        self.assertFalse((self.dir / "spend.jsonl").exists())
        self.assertFalse((self.dir / "spend_state.json").exists())
        self.assertEqual(self.toasts, [])

    def test_claude_calls_go_in_with_model_purpose_and_command(self):
        spend.set_command("20261118-013000-001")
        credit.charge(usage(), model="claude-haiku-5-5", purpose="brain")
        credit.charge(usage(), model="claude-sonnet-5-5", purpose="screen task")
        spend.end_command()
        credit.charge(usage())                               # no model: Haiku
        a, b, c = self.lines()
        self.assertEqual((a["api"], a["model"], a["purpose"], a["command"]),
                         ("anthropic", "claude-haiku-5-5", "brain", "20261118-013000-001"))
        self.assertEqual(a["units"], {"in": 1000, "out": 100, "cache_read": 10000,
                                      "cache_write": 0})
        self.assertAlmostEqual(a["usd"], 0.00025)
        self.assertEqual((b["model"], b["purpose"]), ("claude-sonnet-5-5", "screen task"))
        self.assertAlmostEqual(b["usd"], (1000 * 2 + 10000 * 0.1 + 100 * 10) / 1e6)
        self.assertIsNone(c["command"])

    def test_credit_count_takes_sonnet_at_sonnet_prices(self):
        credit.set_balance(10)
        credit.charge(usage(i=1_000_000, cached=0, out=0), model="claude-sonnet-5-5")
        self.assertAlmostEqual(credit.remaining(), 8.0)

    def test_rotates_at_the_size_limit_and_reads_both(self):
        with mock.patch.object(spend, "MAX_BYTES", 150):
            spend.record("anthropic", "m", {"in": 1}, 0.001, "brain", now=NOW)
            spend.record("anthropic", "m", {"in": 2}, 0.002, "brain", now=NOW + 1)
        self.assertTrue((self.dir / "spend.jsonl.1").exists())
        self.assertEqual([d["units"]["in"] for d in self.lines()], [1, 2])

    def test_bad_lines_are_skipped(self):
        spend.record("anthropic", "m", {"in": 1}, 0.001, "brain", now=NOW)
        with open(self.dir / "spend.jsonl", "a", encoding="utf-8") as f:
            f.write("not json\n{\"ts\": \"x\", \"usd\": 1}\n[1, 2]\n")
        spend.record("anthropic", "m", {"in": 2}, 0.002, "brain", now=NOW)
        self.assertEqual(len(self.lines()), 2)

    def test_many_threads_at_once(self):
        def work():
            for _ in range(40):
                credit.charge(usage(), model="claude-haiku-5-5", purpose="brain")
        threads = [threading.Thread(target=work) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        raw = (self.dir / "spend.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(raw), 240)
        self.assertTrue(all(json.loads(r)["api"] == "anthropic" for r in raw))

    def test_record_never_raises(self):
        with mock.patch.object(spend, "LEDGER", self.dir / "missing" / "\0bad"):
            with self.assertLogs("jarvis", "WARNING"):
                self.assertIsNone(spend.record("anthropic", "m", {}, 0.0, "brain"))


# ---- out of credit: detection ---------------------------------------------------------------

class APIError(Exception):
    def __init__(self, msg, status=None, kind=None):
        super().__init__(msg)
        self.status_code, self.type = status, kind


class DetectTest(unittest.TestCase):
    LOW = ("Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', "
           "'message': 'Your credit balance is too low to access the Anthropic API. Please go "
           "to Plans & Billing to upgrade or purchase credits.'}}")

    def test_anthropic_out_of_credit(self):
        self.assertEqual(spend.anthropic_billing(APIError(self.LOW, 400)),
                         "credit balance too low")
        self.assertIsNotNone(spend.anthropic_billing(APIError("Billing problem", 402)))
        self.assertIsNotNone(spend.anthropic_billing(APIError("x", None, "billing_error")))
        limit = APIError("You have reached your specified API usage limits. You will regain "
                         "access on 2026-12-01 at 00:00 UTC.", 400)
        self.assertIn("spend limit", spend.anthropic_billing(limit))
        self.assertTrue(credit.out_of_credit(APIError(self.LOW, 400)))

    def test_anthropic_transient_is_not_credit(self):
        for e in (APIError("Overloaded", 529), APIError("rate_limit_error", 429),
                  APIError("Internal server error", 500),
                  APIError("credit balance is too low", 429),    # the status wins
                  TimeoutError("timed out"), ConnectionError("reset"),
                  APIError("invalid x-api-key", 401, "authentication_error")):
            self.assertIsNone(spend.anthropic_billing(e), e)
            self.assertFalse(credit.out_of_credit(e))

    def test_elevenlabs_out_of_credit(self):
        cases = [
            (402, {"detail": {"type": "payment_required", "code": "insufficient_credits",
                              "message": "Your account does not have enough credits"}}),
            (401, {"detail": {"status": "quota_exceeded", "message": "This request exceeds "
                              "your quota of 10000. You have 3 credits remaining."}}),
            (401, {"detail": {"status": "detected_unusual_activity",
                              "message": "Unusual activity detected. Free Tier usage "
                                         "disabled."}}),
            (403, {"detail": {"code": "subscription_required", "message": "A paid "
                              "subscription is required"}}),
            (400, "You have insufficient quota to complete this request"),
            (402, None),
        ]
        for status, body in cases:
            self.assertIsNotNone(spend.elevenlabs_billing(status, body), (status, body))

    def test_elevenlabs_other_errors_are_not_credit(self):
        cases = [
            (401, {"detail": {"status": "invalid_api_key", "message": "Invalid API key"}}),
            (429, {"detail": {"code": "concurrent_limit_exceeded", "message": "quota"}}),
            (429, {"detail": {"code": "rate_limit_exceeded"}}),
            (500, {"detail": {"message": "quota service down"}}),
            (503, "maintenance"), (504, ""), (200, {"text": "hi"}),
            (422, {"detail": [{"msg": "invalid keyterms"}]}),
            (400, {"detail": {"message": "invalid keyterms"}}),
        ]
        for status, body in cases:
            self.assertIsNone(spend.elevenlabs_billing(status, body), (status, body))


# ---- pause, notify once, resume -------------------------------------------------------------

class PauseTest(Base):
    def test_pause_notifies_once_and_survives_a_restart(self):
        self.assertTrue(spend.pause("anthropic", "credit balance too low", now=NOW))
        self.assertFalse(spend.pause("anthropic", "again", now=NOW + 5))     # already
        self.assertTrue(spend.paused("anthropic"))
        self.assertFalse(spend.paused("elevenlabs"))
        self.assertEqual(len(self.toasts), 1)
        api, title, text = self.toasts[0]
        self.assertEqual(api, "anthropic")
        self.assertIn("Claude", title)
        self.assertEqual(text, "Claude credit ran out. I'm using the local model now. Top it "
                               "up, then say 'resume Claude'.")
        # Jarvis restarts before the box could say it: still paused, said once after.
        spend.disable()
        self.enable()
        self.assertTrue(spend.paused("anthropic"))
        self.assertEqual(len(self.toasts), 1)
        self.assertEqual(spend.take_notices(), [text])
        self.assertEqual(spend.take_notices(), [])
        spend.disable()
        self.enable()
        self.assertEqual(spend.take_notices(), [])                 # not again after a restart

    def test_resume_then_a_new_failure_pauses_and_notifies_again(self):
        spend.pause("elevenlabs", "quota_exceeded", now=NOW)
        self.assertEqual(spend.take_notices(), [
            "ElevenLabs credit ran out. I'm hearing you with Whisper (local) now. Top it up, "
            "then say 'resume ElevenLabs'."])
        self.assertTrue(spend.resume("elevenlabs", now=NOW + 60))
        self.assertFalse(spend.paused("elevenlabs"))
        self.assertEqual(spend.resumed_at("elevenlabs"), NOW + 60)
        self.assertFalse(spend.resume("elevenlabs"))                # nothing to resume
        self.assertTrue(spend.pause("elevenlabs", "quota_exceeded", now=NOW + 120))
        self.assertEqual(len(self.toasts), 2)
        self.assertEqual(len(spend.take_notices()), 1)

    def test_spend_limit_has_its_own_words(self):
        spend.pause("anthropic", "the console's spend limit was reached")
        self.assertIn("Claude's spend limit was reached", spend.take_notices()[0])

    def test_a_bad_state_file_means_nothing_paused(self):
        (self.dir / "spend_state.json").write_text("{nope", encoding="utf-8")
        spend.disable()
        with self.assertLogs("jarvis", "WARNING"):
            self.enable()
        self.assertFalse(spend.paused("anthropic"))
        self.assertTrue(spend.pause("anthropic"))                  # and it can be written
        self.assertTrue(json.loads((self.dir / "spend_state.json").read_text())
                        ["anthropic"]["paused"])

    def test_a_failing_notification_doesnt_stop_the_pause(self):
        spend.disable()
        spend.enable({}, ledger=self.dir / "s.jsonl", state=self.dir / "st.json",
                     notify=mock.Mock(side_effect=OSError("no toast")))
        with self.assertLogs("jarvis", "WARNING"):
            self.assertTrue(spend.pause("anthropic"))
        self.assertTrue(spend.paused("anthropic"))

    def test_credit_marks_and_says_it_once_and_a_balance_resumes(self):
        credit.out_of_credit(APIError(DetectTest.LOW, 400))
        credit.mark_empty()
        self.assertTrue(spend.paused("anthropic"))
        note = credit.warning(now=NOW)
        self.assertIn("resume Claude", note)
        self.assertIsNone(credit.warning(now=NOW + 10))
        self.assertIsNone(credit.warning(now=NOW + spend.REMIND_S - 1))   # not hourly
        self.assertIn("resume Claude", credit.warning(now=NOW + spend.REMIND_S))  # reminder
        credit.set_balance(25)                                  # he says the new balance
        self.assertFalse(spend.paused("anthropic"))
        credit.mark_empty()
        credit.clear_empty()                                    # Claude answered again
        self.assertFalse(spend.paused("anthropic"))

    def test_no_windows_notification_by_default(self):
        # Design note: he has Windows notifications off; the box says it.
        self.assertFalse(hasattr(spend, "toast"))
        spend.disable()
        spend.enable({}, ledger=self.dir / "s.jsonl", state=self.dir / "st.json")
        self.assertIsNone(spend._notify)
        self.assertTrue(spend.pause("anthropic", now=NOW))
        self.assertEqual(len(spend.take_notices(now=NOW)), 1)

    def test_the_box_reminds_while_still_paused(self):
        spend.pause("elevenlabs", "quota_exceeded", now=NOW)
        self.assertEqual(len(spend.take_notices(now=NOW)), 1)
        self.assertEqual(spend.take_notices(now=NOW + spend.REMIND_S - 1), [])
        self.assertEqual(len(spend.take_notices(now=NOW + spend.REMIND_S)), 1)
        self.assertEqual(spend.take_notices(now=NOW + spend.REMIND_S + 60), [])
        spend.disable()
        self.enable()                                    # the time shown survives a restart
        self.assertEqual(spend.take_notices(now=NOW + spend.REMIND_S + 120), [])
        spend.resume("elevenlabs", now=NOW + spend.REMIND_S + 180)
        self.assertEqual(spend.take_notices(now=NOW + 10 * spend.REMIND_S), [])   # resumed

    def test_the_app_holds_the_out_of_credit_box(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._pending = None
        a.credit_check = True
        a._flash = mock.Mock()
        spend.pause("anthropic", "credit balance too low")
        a._credit_note({"outcome": "done"})
        args, kw = a._flash.call_args
        self.assertIn("Claude credit ran out", args[0])
        self.assertEqual((kw["status"], kw["error"], kw["hold"]),
                         ("Out of credit", True, app_mod.Jarvis.CREDIT_NOTE_S))
        a._flash.reset_mock()
        a._credit_note({"outcome": "done"})               # said; not again right away
        a._flash.assert_not_called()

    def test_flash_waits_the_hold(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.overlay = mock.Mock()
        a.listener = mock.Mock()
        a._superseded = lambda: False
        cut = mock.Mock()
        a._cut_event = lambda: cut
        a._flash("Claude credit ran out.", error=True, status="Out of credit", hold=12.0)
        a.overlay.message.assert_called_once_with("Claude credit ran out.",
                                                  status="Out of credit", error=True)
        cut.wait.assert_called_once_with(12.0)


# ---- who stops calling ------------------------------------------------------------------------

class FakeBackup:
    def __init__(self):
        self.calls = 0

    def decide(self, text, memory, **kw):
        self.calls += 1
        return "media", {"action": "pause"}

    def stop(self):
        pass


class FakeClient:
    def __init__(self, error=None):
        self.error, self.calls = error, []
        self.messages = self

    def create(self, **req):
        self.calls.append(req)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            content=[SimpleNamespace(type="tool_use", name="media", input={"action": "pause"})],
            usage=usage(i=300, cached=3000, out=30), stop_reason="tool_use")


class BrainPauseTest(Base):
    def setUp(self):
        super().setUp()
        saved = sys.modules.get("anthropic")
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("BadRequestError", (Exception,), {})
        sys.modules["anthropic"] = mod
        self.addCleanup(lambda: sys.modules.__setitem__("anthropic", saved) if saved
                        else sys.modules.pop("anthropic", None))

    def brain(self, client):
        from jarvis import cloud_brain
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5"},
                                    client=client)
        b.backup = FakeBackup()
        return b

    def test_out_of_credit_pauses_falls_back_and_stops_calling(self):
        client = FakeClient(APIError(DetectTest.LOW, 400))
        b = self.brain(client)
        with self.assertLogs("jarvis", "WARNING"):
            self.assertEqual(b.decide("pause the video", None), ("media", {"action": "pause"}))
        self.assertEqual(b.last_source, "local")
        self.assertTrue(spend.paused("anthropic"))
        self.assertEqual(len(self.toasts), 1)
        n = len(client.calls)
        b.decide("pause the video", None)                    # paused: Claude not called
        b.decide("pause the video", None)
        self.assertEqual(len(client.calls), n)
        self.assertEqual(b.backup.calls, 3)
        # "Resume Claude": the next command tries Claude again, and it works.
        spend.resume("anthropic")
        client.error = None
        b.decide("pause the video", None)
        self.assertEqual(b.last_source, "claude")
        self.assertGreater(len(client.calls), n)
        line = self.lines()[-1]
        self.assertEqual((line["api"], line["purpose"], line["model"]),
                         ("anthropic", "brain", "claude-haiku-5-5"))

    def test_a_transient_error_is_not_a_pause(self):
        b = self.brain(FakeClient(APIError("Overloaded", 529)))
        with self.assertLogs("jarvis", "WARNING"):
            self.assertEqual(b.decide("pause the video", None)[0], "media")
        self.assertFalse(spend.paused("anthropic"))
        self.assertEqual(self.toasts, [])

    def test_start_skips_the_warm_call_while_paused(self):
        spend.pause("anthropic")
        client = FakeClient()
        b = self.brain(client)
        ready = []
        b.on_ready = ready.append
        b._start_claude()
        self.assertEqual(client.calls, [])
        self.assertTrue(b.claude_ok)
        self.assertEqual(ready, [b])                         # the eyes get set up anyway

    def test_eyes_and_screen_tasks_say_they_need_claude(self):
        from jarvis import agent, eyes
        spend.pause("anthropic")
        client = FakeClient()
        # Not only the paused check between this test and the real mouse and screen
        # (review 2026-11-18): the cursor, the capture and the click are fakes too.
        with mock.patch.object(eyes, "user32", mock.Mock()), \
                mock.patch.object(eyes, "capture", side_effect=AssertionError("capture")), \
                mock.patch.object(eyes, "_click", side_effect=AssertionError("click")):
            res = eyes.Eyes(client, "claude-haiku-5-5").run("click play", 1234)
        self.assertFalse(res.ok)
        self.assertIn("out of credit", res.stopped)
        task = agent.ScreenTask("open the settings", client=client, desktop=object(),
                                progress=lambda *a: None)
        out = task.run()
        self.assertFalse(out.done)
        self.assertIn("resume Claude", out.message)
        self.assertEqual(client.calls, [])


# ---- ElevenLabs -------------------------------------------------------------------------------

class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body
        self.text, self.content = json.dumps(body) if body is not None else "", b""

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class Session:
    def __init__(self, answer):
        self.answer, self.posts = answer, []

    def post(self, url, **kw):
        self.posts.append(kw)
        return self.answer(len(self.posts)) if callable(self.answer) else self.answer

    def get(self, *a, **kw):
        return Resp(200, {})

    def close(self):
        pass


CFG = {"cloud": "elevenlabs", "cloud_mode": "batch", "cloud_model": "scribe_v3",
       "cloud_language": "en",
       "cloud_timeout": 5.0, "cloud_wait": 1.5, "cloud_keepalive": 0, "cloud_rest": 120,
       "cloud_keyterms": True, "cloud_app_terms": list(scribe.APP_TERMS),
       "cloud_max_keyterms": 50}
QUOTA = Resp(401, {"detail": {"status": "quota_exceeded",
                              "message": "This request exceeds your quota of 10000."}})


def tone(seconds=2.0):
    t = np.arange(int(16000 * seconds)) / 16000
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


class ScribeSpendTest(Base):
    def make(self, session, clock=None):
        kw = {"clock": clock} if clock else {}
        return scribe.Scribe(dict(CFG), key="sk_test_key_123", session=session, **kw)

    def test_each_answer_is_a_ledger_line_with_its_command(self):
        sc = self.make(Session(Resp(200, {"text": "open youtube"})))
        call = sc.begin(tone(2.0), ["Jarvis", "Think School"], command="20261118-010101-007")
        self.assertTrue(call.wait(5))
        self.assertEqual(call.text, "open youtube")
        (line,) = self.lines()
        self.assertEqual((line["api"], line["model"], line["purpose"], line["command"]),
                         ("elevenlabs", "scribe_v3", "hearing", "20261118-010101-007"))
        self.assertEqual(line["units"], {"seconds": 2.0, "keyterms": 2})
        self.assertAlmostEqual(line["usd"], 2.0 * 0.25 / 3600, places=8)

    def test_errors_cost_nothing(self):
        sc = self.make(Session(Resp(500, {"detail": {"message": "oops"}})))
        with self.assertRaises(scribe.ScribeError):
            sc.transcribe(tone())
        self.assertEqual(self.lines(), [])
        self.assertFalse(spend.paused("elevenlabs"))

    def test_quota_pauses_whisper_takes_over_until_resumed(self):
        t = [1000.0]
        session = Session(QUOTA)
        sc = self.make(session, clock=lambda: t[0])
        with self.assertLogs("jarvis", "WARNING"):
            with self.assertRaises(scribe.ScribeError) as e:
                sc.transcribe(tone(), ["Jarvis"])
        self.assertIn("out of credit", str(e.exception))
        self.assertNotIn("sk_test_key_123", str(e.exception))
        self.assertFalse(sc._no_terms)            # not mistaken for refused keyterms
        self.assertTrue(spend.paused("elevenlabs"))
        self.assertFalse(sc.available())          # the listener won't call it
        self.assertEqual(len(self.toasts), 1)
        for _ in range(3):
            sc.outcome(False)                     # the listener's strikes meanwhile
        # He tops up and says "resume ElevenLabs": usable at once, no 120 s rest left.
        spend.resume("elevenlabs")
        self.assertTrue(sc.available())
        session.answer = Resp(200, {"text": "play kesariya"})
        self.assertEqual(sc.transcribe(tone()), "play kesariya")
        self.assertEqual(len(self.lines()), 1)

    def test_nothing_is_sent_while_paused(self):
        spend.pause("elevenlabs")
        session = Session(Resp(200, {"text": "x"}))
        sc = self.make(session)
        with self.assertRaises(scribe.ScribeError):
            sc.transcribe(tone())
        self.assertEqual(session.posts, [])

    def test_make_scribe_says_it_is_paused(self):
        spend.pause("elevenlabs")
        with mock.patch.object(scribe, "find_key", return_value="sk_x"), \
                mock.patch.object(scribe.Scribe, "start"):
            with self.assertLogs("jarvis", "WARNING") as logs:
                sc = scribe.make_scribe(dict(CFG))
        self.assertIsNotNone(sc)
        self.assertIn("paused", "\n".join(logs.output))


# ---- the fixed phrases ----------------------------------------------------------------------

class PhrasesTest(unittest.TestCase):
    TRACK = [
        ("how much have we spent", {}),
        ("Hey Jarvis, how much did I spend in the last 3 days?", {"days": 3}),
        ("spending today", {"period": "today"}),
        ("spending this week", {"period": "week"}),
        ("spend on the last 50 commands", {"commands": 50}),
        ("how much on Claude this week", {"api": "anthropic", "period": "week"}),
        ("how much on cloud this week", {"api": "anthropic", "period": "week"}),
        ("kitna kharcha hua", {}),
        ("Claude pe kitna kharcha hua", {"api": "anthropic"}),
        ("aaj kitna kharcha hua", {"period": "today"}),
        ("pichhle 3 din mein kitna kharcha hua", {"days": 3}),
        ("how much have we spent so far", {"period": "all"}),
        ("how much did we spend in the last three days", {"days": 3}),
        ("how much did I spend on ElevenLabs in the past week",
         {"api": "elevenlabs", "days": 7}),
        ("how much did we spend on eleven labs yesterday",
         {"api": "elevenlabs", "period": "yesterday"}),
        ("show me my spending", {}),
        ("what has Jarvis cost me this month", {"period": "month"}),
        ("how much has Claude cost us so far", {"api": "anthropic", "period": "all"}),
        ("how much did we spend on the last twenty five commands", {"commands": 25}),
        ("tell me how much we have spent in the last 24 hours", {"hours": 24}),
        ("how much have we spent on each API", {}),
        ("spend report", {}),
        ("how much did we spend in the last 2 weeks", {"days": 14}),
        ("how much did we spend in the past month", {"days": 30}),
        ("what did I spend on the last command", {"commands": 1}),
        # 2026-11-24 23:00: "till date" went to a web search.
        ("How much have we spent till date?", {"period": "all"}),
        ("how much have we spent till today", {"period": "all"}),
        ("how much have we spent up till now", {"period": "all"}),
        ("how much have we spent yet", {"period": "all"}),
        ("how much have we spent since the beginning", {"period": "all"}),
    ]
    RESUME = [
        ("resume Claude", "anthropic"), ("Claude is topped up", "anthropic"),
        ("resume cloud", "anthropic"), ("I topped up Claude", "anthropic"),
        ("Hey Jarvis, I've topped up Claude.", "anthropic"),
        ("continue with ElevenLabs", "elevenlabs"), ("turn ElevenLabs back on", "elevenlabs"),
        ("turn eleven labs back on", "elevenlabs"), ("resume 11 labs", "elevenlabs"),
        ("ElevenLabs is recharged", "elevenlabs"), ("use Claude again", "anthropic"),
        ("Claude wapas chalu karo", "anthropic"), ("resume all the APIs", "all"),
    ]
    NOT_MINE = [
        "how much did I spend on Amazon", "how much does the iPhone cost",
        "how much did it cost", "we're spending too much time on this", "open Claude",
        "switch to Claude", "turn on Claude", "resume", "continue", "resume the video",
        "how much data have we used", "kitna time hua", "play the spending song",
        "search how much people spend on rent",
    ]

    def test_tracker_phrases(self):
        for text, args in self.TRACK:
            with self.subTest(text=text):
                self.assertEqual(commands.match(text, "model"), ("spend", args))

    def test_resume_phrases(self):
        for text, api in self.RESUME:
            with self.subTest(text=text):
                self.assertEqual(commands.match(text, "model"), ("api_resume", {"api": api}))

    def test_other_words_are_left_alone(self):
        for text in self.NOT_MINE:
            with self.subTest(text=text):
                m = commands.match(text, "model")
                self.assertNotIn(m and m[0], ("spend", "api_resume"))

    def test_the_credit_phrases_still_win(self):
        self.assertEqual(commands.match("how much Claude credit is left", "model"),
                         ("credit", {}))
        self.assertEqual(commands.match("my Claude credit is 87 dollars", "model"),
                         ("credit", {"set": "87.00"}))
        self.assertEqual(commands.match("I topped up Claude with 20 dollars", "model"),
                         ("credit", {"add": "20.00"}))
        self.assertEqual(commands.match("shut down", "model"), ("jarvis_shutdown", {}))

    def test_any_we_spent_question_after_claude(self):
        # The after-check on Claude's choice: "how much have we spent <anything>" with
        # nothing else named is the tracker; spending on something else is not.
        from jarvis import brain
        for text in ("how much have we spent since Monday", "how much did we spend",
                     "how much has Jarvis burned", "how much have we spent on Claude"):
            self.assertTrue(brain.asks_spend(text), text)
        for text in ("how much did I spend on Amazon", "how much have we spent on the trip",
                     "how much have I spent at the mall", "how much did we spend for dinner"):
            self.assertFalse(brain.asks_spend(text), text)

    def test_numbers_in_words(self):
        for words, n in (("fifty", 50), ("twenty five", 25), ("twenty-five", 25),
                         ("a hundred", 100), ("one hundred and twenty", 120),
                         ("a couple of", 2), ("12", 12), ("thirteen", 13)):
            self.assertEqual(commands._word_number(words), n, words)
        self.assertIsNone(commands._word_number("lots"))


# ---- the tracker ------------------------------------------------------------------------------

class TrackerTest(Base):
    def setUp(self):
        super().setUp()
        add = lambda days, api, model, units, usd, purpose: spend.record(   # noqa: E731
            api, model, units, usd, purpose, now=NOW - days * 86400)
        add(0.04, "anthropic", "claude-haiku-5-5", {"in": 1000, "out": 50}, 0.001, "brain")
        add(1.5, "anthropic", "claude-sonnet-5-5", {"in": 9000, "out": 900}, 0.05,
            "screen task")
        add(2.5, "elevenlabs", "scribe_v3", {"seconds": 60.0, "keyterms": 10},
            60 * 0.25 / 3600, "hearing")
        add(10, "anthropic", "claude-haiku-5-5", {"in": 1}, 1.0, "brain")

    def test_windows(self):
        start, end, words = spend.window({}, NOW)
        self.assertEqual((start, end, words), (NOW - 7 * 86400, NOW, "in the last 7 days"))
        noon = datetime.fromtimestamp(NOW)
        midnight = noon.replace(hour=0).timestamp()
        self.assertEqual(spend.window({"period": "today"}, NOW)[:2], (midnight, NOW))
        y0 = (noon.replace(hour=0) - timedelta(days=1)).timestamp()
        self.assertEqual(spend.window({"period": "yesterday"}, NOW)[:2], (y0, midnight))
        monday = (noon.replace(hour=0) - timedelta(days=noon.weekday())).timestamp()
        self.assertEqual(spend.window({"period": "week"}, NOW)[0], monday)
        first = noon.replace(day=1, hour=0).timestamp()
        self.assertEqual(spend.window({"period": "month"}, NOW)[0], first)
        self.assertEqual(spend.window({"hours": 5}, NOW)[0], NOW - 5 * 3600)
        self.assertEqual(spend.window({"period": "all"}, NOW)[0], 0.0)

    def test_totals_per_api_and_window(self):
        s = spend.summarize({}, now=NOW, ledger=self.dir / "spend.jsonl")
        self.assertEqual(set(s["apis"]), {"anthropic", "elevenlabs"})
        self.assertEqual(s["apis"]["anthropic"]["calls"], 2)
        self.assertAlmostEqual(s["apis"]["anthropic"]["usd"], 0.051)
        self.assertEqual(s["apis"]["elevenlabs"]["units"]["seconds"], 60.0)
        self.assertAlmostEqual(spend.summarize({"days": 1}, now=NOW)["usd"], 0.001)
        self.assertAlmostEqual(spend.summarize({"period": "all"}, now=NOW)["usd"],
                               1.051 + 60 * 0.25 / 3600)
        only = spend.summarize({"period": "all"}, "elevenlabs", now=NOW)
        self.assertEqual(set(only["apis"]), {"elevenlabs"})

    def test_last_n_commands_from_the_command_log(self):
        with open(self.dir / "command_log.jsonl", "w", encoding="utf-8") as f:
            for days in (9, 3, 2, 1, 0.05):         # the last: 72 min ago
                t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - days * 86400))
                f.write(json.dumps({"t": t, "heard": "x"}) + "\n")
            f.write("garbage\n")
        s = spend.summarize({"commands": 3}, now=NOW)       # since 2 days ago
        self.assertEqual(s["words"], "over your last 3 commands")
        self.assertAlmostEqual(s["usd"], 0.051)
        self.assertAlmostEqual(spend.summarize({"commands": 1}, now=NOW)["usd"], 0.001)
        # fewer commands than asked: since the first one (9 days ago), not the 10-day line
        self.assertAlmostEqual(spend.summarize({"commands": 99}, now=NOW)["usd"],
                               0.051 + 60 * 0.25 / 3600)

    def test_the_box_text(self):
        credit.set_balance(40)
        spend.pause("elevenlabs", "quota_exceeded", now=NOW)
        text = spend.report({}, now=NOW)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("Spent in the last 7 days: $0.055, about Rs 4.9"),
                        lines[0])
        self.assertIn("Claude: $0.051 (Rs 4.5), 2 calls (Sonnet $0.050, Haiku $0.0010)", text)
        self.assertIn("ElevenLabs: $0.0042 (Rs 0.37), 1 call, 1.0 min of audio; free tier",
                      text)
        self.assertIn("of 270 min used this month", text)
        self.assertIn("PAUSED (out of credit since", text)
        self.assertIn("resume ElevenLabs", text)
        self.assertIn("Claude credit left: about $40.00", text)
        self.assertNotIn("OpenAI", text)
        claude_only = spend.report({"period": "all"}, "anthropic", now=NOW)
        self.assertTrue(claude_only.startswith("Spent on Claude so far: $1.05"), claude_only)
        self.assertNotIn("ElevenLabs", claude_only)

    def test_an_empty_ledger(self):
        (self.dir / "spend.jsonl").unlink()
        text = spend.report({"days": 3}, now=NOW)
        self.assertIn("Spent in the last 3 days: $0, about Rs 0 (nothing counted yet", text)

    def test_counting_started_later_than_asked(self):
        text = spend.report({"days": 30}, now=NOW)
        self.assertIn("(counting since", text)

    def test_plans_for_the_app(self):
        self.assertIsNone(spend.plan("media", {"action": "pause"}))
        p = spend.plan("spend", {"api": "anthropic", "period": "week"})
        self.assertEqual(p.label, "Spending  ·  this week  ·  Claude")
        self.assertTrue(p.run().startswith("Spent on Claude this week"))
        spend.pause("anthropic")
        p = spend.plan("api_resume", {"api": "anthropic"})
        self.assertEqual(p.label, "Resume  ·  Claude")
        self.assertIn("Claude is back on", p.run())
        self.assertFalse(spend.paused("anthropic"))
        self.assertIn("wasn't paused", spend.plan("api_resume", {"api": "anthropic"}).run())
        spend.pause("anthropic")
        spend.pause("elevenlabs")
        out = spend.plan("api_resume", {"api": "all"}).run()
        self.assertIn("Claude and ElevenLabs are back on", out)
        self.assertFalse(spend.paused("elevenlabs"))


class AppRoutingTest(Base):
    """'How much have we spent' and 'resume Claude' through the app's own path."""

    def make_app(self):
        from jarvis import app as app_mod
        from jarvis import tools
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
                 "overlay": {"hold_ms": 0}}
        a.brain = mock.Mock()
        a.tools = tools.Tools.__new__(tools.Tools)
        a.overlay = mock.Mock()
        a.memory = mock.Mock()
        a._ctx = None
        a._cancel = threading.Event()
        a._pending = None
        a._duck = None
        a.follow_up = None
        a.dry_run = False
        a._flash = mock.Mock()
        a._ran = mock.Mock()
        a._resume_after = mock.Mock(return_value=False)
        return a

    def test_tracker_and_resume_never_reach_the_brain(self):
        spend.record("anthropic", "claude-haiku-5-5", {"in": 1}, 0.002, "brain")
        a = self.make_app()
        entry = {}
        a._decide_and_act("How much have we spent this week?", 0, None, entry, {})
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "spend")
        self.assertTrue(entry["outcome"].startswith("done: Spent this week"))
        shown, kw = a._flash.call_args
        self.assertIn("Claude:", shown[0])
        self.assertTrue(kw.get("reading"))
        spend.pause("anthropic")
        entry = {}
        a._decide_and_act("Resume Claude.", 0, None, entry, {})
        a.brain.decide.assert_not_called()
        self.assertEqual(entry["tool"], "api_resume")
        self.assertFalse(spend.paused("anthropic"))


class ReportScriptTest(Base):
    def test_prints_the_same_list(self):
        spend.record("anthropic", "claude-haiku-5-5", {"in": 1}, 0.002, "brain")
        spec = importlib.util.spec_from_file_location("spend_report",
                                                      ROOT / "scripts" / "spend_report.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = mod.main(["--days", "2", "--detail", "--ledger",
                             str(self.dir / "spend.jsonl")])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Spent in the last 2 days: $0.0020", text)
        self.assertIn("model claude-haiku-5-5: $0.0020", text)
        self.assertIn(f"Prices (checked {spend.PRICES_CHECKED})", text)
        self.assertIn("approximate", text)


class EmptyLedgerTextTest(unittest.TestCase):
    """A new install's report names no date from the author's own install (2026-12-02)."""

    def test_nothing_counted_yet(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from jarvis import spend as sp
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sp, "LEDGER", Path(d) / "spend.jsonl"):
            text = sp.format_report(sp.summarize(), rate=88)
        self.assertIn("(nothing counted yet)", text)
        self.assertNotIn("2026", text)


if __name__ == "__main__":
    unittest.main()
