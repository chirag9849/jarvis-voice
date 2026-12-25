"""Daily use counts (suite/usage.py): read-only counts from each app's own files, numbers only, sent after the hourly
check. Fake service, temp folders, made-up rows: never the owner's real files, never the network."""
import contextlib
import datetime as dt
import io
import json
import unittest
from pathlib import Path

from suite import cli, manage, usage
from suite.context import make_ctx
from suite.world import HttpReply

from tests.suite_fakes import FakeService, FakeWorld, friend_files, have_crypto, make_key, temp_root, write_part

WORDS = "play the secret song on Netflix"       # a command's words: must never leave the PC
TITLE = "My private note title"


def day(world, back=0) -> str:
    return (dt.datetime.fromtimestamp(world.clock).date() - dt.timedelta(days=back)).isoformat()


def stamp(world, back=0, time="10:00:00") -> str:
    return f"{day(world, back)} {time}"


def write_lines(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")


class ReaderTests(unittest.TestCase):
    """The three readers on their own: no Suite, no service."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def test_jarvis_counts_by_outcome_and_skips_wake_rows(self):
        w = self.world
        write_lines(self.root / "data" / "command_log.jsonl", [
            {"t": stamp(w, 1), "text": WORDS, "outcome": "done", "source": "voice"},
            {"t": stamp(w, 1), "text": WORDS, "outcome": "failed: no tab"},
            {"t": stamp(w, 1), "text": WORDS, "outcome": "ignored (no request)"},
            {"t": stamp(w, 1), "text": "", "outcome": "done", "source": "wake"},      # Jarvis's own pause on a wake
            {"t": stamp(w, 0), "text": WORDS, "outcome": "answered"},
            {"t": stamp(w, 0), "text": WORDS, "outcome": "error: the brain failed"},
            {"t": stamp(w, 0), "text": WORDS, "outcome": "asked: which show?"},
            "not json at all",
            {"no_time": True},
        ])
        got = usage.jarvis_counts(self.root, day(w, 13))
        self.assertEqual(got[day(w, 1)], {"commands": 3, "done": 1, "failed": 1, "ignored": 1})
        self.assertEqual(got[day(w, 0)], {"commands": 3, "done": 1, "failed": 1, "ignored": 0})

    def test_jarvis_reads_the_rotated_copy_only_when_needed(self):
        w = self.world
        log = self.root / "data" / "command_log.jsonl"
        write_lines(log.with_name("command_log.jsonl.1"), [{"t": stamp(w, 5), "outcome": "done"}])
        write_lines(log, [{"t": stamp(w, 2), "outcome": "done"}])
        got = usage.jarvis_counts(self.root, day(w, 13))
        self.assertEqual(sorted(got), [day(w, 5), day(w, 2)])
        # the newer file already starts before the window: the rotated copy is not opened
        log.write_text("", encoding="utf-8")
        write_lines(log, [{"t": stamp(w, 6), "outcome": "done"}, {"t": stamp(w, 2), "outcome": "done"}])
        write_lines(log.with_name("command_log.jsonl.1"), [{"t": stamp(w, 3), "outcome": "done"}])
        got = usage.jarvis_counts(self.root, day(w, 4))
        self.assertEqual(sorted(got), [day(w, 2)])

    def test_reading_stops_at_the_first_older_day(self):
        w = self.world
        write_lines(self.root / "data" / "command_log.jsonl",
                    [{"t": stamp(w, 30), "outcome": "done"}] * 3 + [{"t": stamp(w, 1), "outcome": "done"}])
        got = usage.jarvis_counts(self.root, day(w, 13))
        self.assertEqual(list(got), [day(w, 1)])

    def test_second_brain_counts(self):
        w = self.world
        write_lines(self.root / "data" / "journal.jsonl", [
            {"t": stamp(w, 0), "type": "look", "app": "Excel", "title": TITLE},
            {"t": stamp(w, 0), "type": "look"},
            {"t": stamp(w, 0), "type": "card", "headline": TITLE},
            {"t": stamp(w, 0), "type": "saved", "title": TITLE},
            {"t": stamp(w, 0), "type": "saved", "reread": True},
            {"t": stamp(w, 0), "type": "action", "verdict": "implemented"},
            {"t": stamp(w, 0), "type": "action", "verdict": "copied"},
            {"t": stamp(w, 0), "type": "action", "verdict": "undone"},
            {"t": stamp(w, 1), "type": "action", "verdict": "undone"},             # never below zero
        ])
        got = usage.second_brain_counts(self.root, day(w, 13))
        self.assertEqual(got[day(w, 0)], {"looks": 2, "cards": 1, "saved": 1, "used": 1})
        self.assertEqual(got[day(w, 1)]["used"], 0)

    def test_agents_counts_leave_upkeep_out(self):
        w = self.world
        ledger = self.root / "events.jsonl"
        iso = f"{day(w, 0)}T09:00:00+05:30"
        write_lines(ledger, [
            {"ts": iso, "agent": "friend-agent", "kind": "ping", "text": WORDS},
            {"ts": iso, "agent": "friend-agent", "kind": "ack"},
            {"ts": iso, "agent": "friend-agent", "kind": "done"},
            {"ts": iso, "agent": "friend-agent", "kind": "health"},
            {"ts": iso, "agent": "friend-agent", "kind": "restart"},
        ])
        got = usage.agents_counts(ledger, day(w, 13))
        self.assertEqual(got[day(w, 0)], {"events": 3, "pings": 1, "acks": 1})

    def test_missing_files_count_nothing(self):
        self.assertEqual(usage.jarvis_counts(self.root / "nope", "2000-01-01"), {})
        self.assertEqual(usage.second_brain_counts(self.root / "nope", "2000-01-01"), {})
        self.assertEqual(usage.agents_counts(self.root / "nope.jsonl", "2000-01-01"), {})

    def test_window_is_fourteen_days_and_never_before_activation(self):
        w = self.world
        self.assertEqual(usage.window(w.clock), (day(w, 13), day(w, 0)))
        self.assertEqual(usage.window(w.clock, w.clock - 2 * 86400), (day(w, 2), day(w, 0)))


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class SendTests(unittest.TestCase):
    """A friend copy with Jarvis, Second Brain and one agent, activated, three days later."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        key, public, _ = make_key()
        friend_files(self.root / "suite", public)
        write_part(self.root, "jarvis")
        write_part(self.root, "second-brain")
        write_part(self.root, "agents/friend-agent")
        self.world = FakeWorld()
        self.service = FakeService(self.world, key)
        self.posts = []
        inner = self.service.handle

        def handle(method, url, body, headers):
            if url.endswith("/usage"):
                self.posts.append({"url": url, "body": body, "headers": headers})
                return HttpReply(self.usage_status, b'{"ok":true}')
            return inner(method, url, body, headers)

        self.usage_status = 200
        self.world.http_handler = handle
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.ctx.access.activate("abcd-2345")
        data = self.ctx.state.read()
        data["selected"] = ["jarvis", "second-brain", "friend-agent"]
        self.ctx.state.save(data)
        self.world.clock += 3 * 86400
        w = self.world
        write_lines(self.root / "jarvis" / "data" / "command_log.jsonl", [
            {"t": stamp(w, 10), "text": WORDS, "outcome": "done"},     # before the activation: never sent
            {"t": stamp(w, 1), "text": WORDS, "outcome": "done"},
            {"t": stamp(w, 0), "text": WORDS, "outcome": "failed: x"},
        ])
        write_lines(self.root / "second-brain" / "data" / "journal.jsonl",
                    [{"t": stamp(w, 0), "type": "card", "headline": TITLE}])
        write_lines(self.root / "agents" / "_shared" / "ledger" / "events.jsonl",
                    [{"ts": f"{day(w, 0)}T08:00:00+05:30", "agent": "friend-agent", "kind": "ping", "text": WORDS}])

    def tearDown(self):
        self.tmp.cleanup()

    def fresh(self):
        return make_ctx(self.root, self.world, self.root / "suite")

    def test_collect_gives_numbers_only(self):
        rows = usage.collect(self.ctx, self.world.clock - 3 * 86400)
        w = self.world
        self.assertEqual(rows, [
            {"part": "jarvis", "date": day(w, 1), "commands": 1, "done": 1, "failed": 0, "ignored": 0},
            {"part": "jarvis", "date": day(w, 0), "commands": 1, "done": 0, "failed": 1, "ignored": 0},
            {"part": "second-brain", "date": day(w, 0), "looks": 0, "cards": 1, "saved": 0, "used": 0},
            {"part": "agents", "date": day(w, 0), "events": 1, "pings": 1, "acks": 0},
        ])
        for r in rows:
            for k, v in r.items():
                self.assertTrue(k in ("part", "date") or isinstance(v, int))

    def test_send_posts_counts_and_nothing_else(self):
        self.assertEqual(usage.send(self.ctx), "sent")
        self.assertEqual(len(self.posts), 1)
        raw = self.posts[0]["body"].decode()
        body = json.loads(raw)
        self.assertEqual(set(body), {"invite", "pc", "days"})
        self.assertEqual(body["invite"], "inv-1")
        self.assertEqual(len(body["days"]), 4)
        for secret in (WORDS, TITLE, "secret", "Netflix", "friend-agent", str(self.root), "machine-one"):
            self.assertNotIn(secret, raw)
        self.assertNotIn(day(self.world, 10), raw)
        self.assertTrue(self.posts[0]["url"].endswith("/usage"))

    def test_same_counts_are_not_sent_again_within_a_day(self):
        self.assertEqual(usage.send(self.ctx), "sent")
        self.world.clock += 3600
        self.assertEqual(usage.send(self.ctx), "same")
        write_lines(self.root / "jarvis" / "data" / "command_log.jsonl",
                    [{"t": stamp(self.world, 0, "23:59:00"), "outcome": "done"}])
        self.assertEqual(usage.send(self.ctx), "sent")
        self.world.clock += 25 * 3600
        self.assertIn(usage.send(self.ctx), ("sent", "nothing"))
        self.assertEqual(len(self.posts), 3)

    def test_switch_off_and_on(self):
        usage.set_switch(self.ctx, False)
        self.assertEqual(usage.send(self.fresh()), "off")
        self.assertEqual(self.posts, [])
        self.assertIn("switched off", usage.why_not(self.fresh()))
        usage.set_switch(self.ctx, True)
        self.assertEqual(usage.send(self.fresh()), "sent")

    def test_trial_never_sends(self):
        data = self.ctx.state.read()
        data["trial"] = True
        self.ctx.state.save(data)
        ctx = self.fresh()
        if not ctx.trial:
            self.skipTest("trial is marked another way in this copy")
        self.assertEqual(usage.send(ctx), "off")
        self.assertEqual(self.posts, [])

    def test_a_failed_send_never_raises_and_is_tried_again(self):
        self.usage_status = 404                       # an older service with no /usage
        self.assertEqual(usage.send(self.ctx), "failed")
        self.usage_status = 200
        self.assertEqual(usage.send(self.ctx), "sent")

        def boom(*a, **k):
            raise OSError("no network")
        self.world.http_handler = boom
        self.world.clock += 2 * 86400
        self.assertEqual(usage.send(self.fresh()), "failed")

    def test_hourly_check_sends_after_an_active_answer(self):
        code = cli.main(["--root", str(self.root), "check", "--quiet"], world=self.world,
                        suite_dir=self.root / "suite")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.posts), 1)
        urls = [r["url"] for r in self.world.requests] if self.world.requests else []
        if urls:
            self.assertLess(max(i for i, u in enumerate(urls) if u.endswith("/check")),
                            max(i for i, u in enumerate(urls) if u.endswith("/usage")))

    def test_check_still_ok_when_the_usage_send_fails(self):
        self.usage_status = 500
        code = cli.main(["--root", str(self.root), "check", "--quiet"], world=self.world,
                        suite_dir=self.root / "suite")
        self.assertEqual(code, 0)
        self.assertEqual(self.fresh().access.status(), "ok")

    def test_cancelled_invite_sends_nothing(self):
        self.service.state = "cancelled"
        cli.main(["--root", str(self.root), "check", "--quiet"], world=self.world, suite_dir=self.root / "suite")
        self.assertEqual(self.posts, [])

    def test_usage_command_shows_the_numbers_and_flips_the_switch(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["--root", str(self.root), "usage"], world=self.world, suite_dir=self.root / "suite")
        text = out.getvalue()
        self.assertIn("is on", text)
        self.assertIn("jarvis: commands 1, done 1", text)
        self.assertIn("usage off", text)
        self.assertNotIn(WORDS, text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["--root", str(self.root), "usage", "off", "--json"], world=self.world,
                     suite_dir=self.root / "suite")
        data = json.loads(out.getvalue())
        self.assertFalse(data["on"])
        self.assertIn("Nothing below is sent", data["words"])
        self.assertIn("Jarvis: 1 commands, 1 done", data["words"])           # the same numbers, for the Nova window
        self.assertNotIn(WORDS, data["words"])
        self.assertEqual(manage.dashboard(self.fresh(), quick=True)["usage"], {"on": False})
        usage.set_switch(self.fresh(), True)
        self.assertEqual(manage.dashboard(self.fresh(), quick=True)["usage"], {"on": True})
        self.assertIn("go to the person who invited you", usage.plain_words(self.fresh()))
        usage.set_switch(self.fresh(), False)
        self.assertIs(self.fresh().state.read().get(usage.FLAG), False)
        self.assertEqual(usage.send(self.fresh()), "off")


class OpenCopyTests(unittest.TestCase):
    def test_open_copy_never_sends_and_says_why(self):
        with temp_root() as tmp:
            root = Path(tmp)
            write_part(root, "jarvis")
            world = FakeWorld()
            ctx = make_ctx(root, world, root / "suite")
            self.assertNotEqual(ctx.mode, "friend")
            self.assertEqual(usage.send(ctx), "off")
            self.assertIn("no invite", usage.why_not(ctx))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.main(["--root", str(root), "usage", "on"], world=world, suite_dir=root / "suite")
            self.assertIn("no invite", out.getvalue())
            self.assertEqual(world.requests, [])


if __name__ == "__main__":
    unittest.main()
