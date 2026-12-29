"""Telegram link (jarvis/telegram_link.py): fake Telegram API, temp pairing file, fake
clocks. No network, ever."""
import json
import logging
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import telegram_link as tg
from jarvis import tools

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


class FakeApi:
    """getUpdates hands out queued batches, else blocks like a long poll until abort()."""

    def __init__(self, token, fail=None):
        assert token == TOKEN
        self.updates: "queue.Queue[list]" = queue.Queue()
        self.sent = []
        self.calls = []
        self.fail = fail
        self._abort = threading.Event()

    def call(self, method, params, timeout):
        self.calls.append((method, dict(params)))
        if self.fail:
            raise self.fail
        if method == "sendMessage":
            self.sent.append((params["chat_id"], params["text"]))
            return {}
        if params.get("offset") == -1:
            return []
        try:
            got = self.updates.get(timeout=min(timeout, 5))     # a long poll answers as soon as one comes
        except queue.Empty:
            got = []
        if self._abort.is_set():
            raise tg.ApiError("ConnectionAbortedError: aborted")
        return got

    def abort(self):
        self._abort.set()
        self.updates.put([])     # wakes the poll


class Hooks:
    def __init__(self):
        self.commands = []
        self.shown = []
        self.voice_notes = []         # heard=True: the words came from a voice note

    def run_command(self, text, source, heard=False):
        self.commands.append((text, source))
        self.voice_notes.append(heard)
        return f"did: {text}"

    def show(self, text, **kw):
        self.shown.append(text)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(tg, "FILE", Path(self.tmp.name) / "telegram.json")
        self.p.start()
        self.t = [1000.0]
        self.now = [1_800_000_000.0]
        self.away = [False]
        self.apis = []

        def api(token):
            a = FakeApi(token)
            self.apis.append(a)
            return a
        tg.enable({}, token=lambda: TOKEN, api=api, clock=lambda: self.t[0],
                  now=lambda: self.now[0], is_away=lambda: self.away[0], code=lambda: "482913")
        self.hooks = Hooks()

    def tearDown(self):
        tg.stop()
        self.p.stop()
        self.tmp.cleanup()
        while not tg._outbox.empty():
            tg._outbox.get_nowait()

    def msg(self, text, chat=777, kind="private", date=None):
        return {"update_id": 1, "message": {"chat": {"id": chat, "type": kind}, "text": text,
                                            "date": int(date if date is not None else self.now[0])}}

    def drained(self):
        out = []
        while not tg._outbox.empty():
            out.append(tg._outbox.get_nowait())
        return out


class PairingTests(Base):
    def test_pair_flow_and_other_chats_ignored(self):
        tg._st["hooks"] = self.hooks
        with mock.patch.object(tg, "running", return_value=True):
            self.assertEqual(tg.pair(), "Telegram pairing code: 482913. Send it to your bot within 5 minutes.")
            tg.handle(self.msg("111111", chat=666))                # wrong code: no reply
            tg.handle(self.msg("482913", chat=555, kind="group"))   # groups never pair
            self.assertIsNone(tg.paired_chat())
            tg.handle(self.msg("482 913", chat=777))
        self.assertEqual(tg.paired_chat(), 777)
        self.assertEqual(self.hooks.shown, ["Telegram is paired."])
        self.assertEqual([c for c, _ in self.drained()], [777])
        tg.handle(self.msg("pause the music", chat=666))
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual(self.drained(), [])

    def test_code_expires_and_five_wrong_cancel(self):
        with mock.patch.object(tg, "running", return_value=True):
            tg.pair()
            self.t[0] += 301
            tg.handle(self.msg("482913"))
            self.assertIsNone(tg.paired_chat())
            tg.pair()
            for _ in range(5):
                tg.handle(self.msg("000000", chat=9))
            tg.handle(self.msg("482913", chat=9))       # that chat had its five tries
            self.assertIsNone(tg.paired_chat())
            for c in range(10, 10 + tg.PAIR_TRIES_ALL):    # many chats together cancel the code
                tg.handle(self.msg("000000", chat=c))
            tg.handle(self.msg("482913"))
        self.assertIsNone(tg.paired_chat())

    def test_a_strangers_wrong_codes_never_cancel_his_pairing(self):
        with mock.patch.object(tg, "running", return_value=True):
            tg.pair()
            for _ in range(5):
                tg.handle(self.msg("000000", chat=9))
            tg.handle(self.msg("482913", chat=777))
        self.assertEqual(tg.paired_chat(), 777)

    def test_no_token(self):
        tg.enable({}, token=lambda: "")
        self.assertEqual(tg.pair(), tg.NO_TOKEN)
        self.assertEqual(tg.status(), tg.NO_TOKEN)
        self.assertFalse(tg.start(self.hooks))

    def test_unpair_and_status(self):
        tg._save({"chat_id": 777})
        with mock.patch.object(tg, "running", return_value=True):
            tg._st["state"] = "online"
            self.assertEqual(tg.status(), "Telegram is paired and listening.")
            self.assertEqual(tg.unpair(), "Telegram is unpaired. Messages from it are ignored now.")
            self.assertIsNone(tg.paired_chat())
            self.assertEqual(tg.status(), "Telegram is on but not paired. Say \"pair my Telegram\".")


class CommandTests(Base):
    def setUp(self):
        super().setUp()
        tg._save({"chat_id": 777})
        tg._st["hooks"] = self.hooks

    def test_command_runs_with_telegram_source_and_replies(self):
        tg.handle(self.msg("pause the music"))
        self.assertEqual(self.hooks.commands, [("pause the music", "telegram")])
        self.assertEqual(self.drained(), [(777, "did: pause the music")])

    def test_filters(self):
        # The "allowed" twice filter is the full_access = false rule since 2026-11-22
        # (with full access a typed "allowed, allowed" is his OK for a delete).
        tg._cfg["full_access"] = False
        tg.handle(self.msg("send hi to mom allowed allowed"))
        tg.handle(self.msg("x " * 200))
        tg.handle(self.msg("old one", date=self.now[0] - 500))
        tg.handle(self.msg("/start"))
        self.assertEqual(self.hooks.commands, [])
        replies = [t for _, t in self.drained()]
        self.assertEqual(len(replies), 3)
        self.assertIn("only counts when you say it at the PC", replies[0])

    def test_forwarded_messages_never_run(self):
        # Review 2026-11-22: a forwarded message (or one via a bot) is someone else's words.
        for key in ("forward_origin", "forward_from", "forward_from_chat", "via_bot"):
            m = self.msg("delete the old folder")
            m["message"][key] = {"id": 1}
            tg.handle(m)
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual([t for _, t in self.drained()], [tg.NOT_TYPED] * 4)

    def test_rate_limit(self):
        for i in range(13):
            tg.handle(self.msg(f"what time is it {i}"))
        self.assertEqual(len(self.hooks.commands), 10)
        self.assertEqual(sum("Too many" in t for _, t in self.drained()), 1)
        self.t[0] += 61
        tg.handle(self.msg("what time is it"))
        self.assertEqual(len(self.hooks.commands), 11)

    def test_forward_only_when_away_and_never_secrets(self):
        with mock.patch.object(tg, "running", return_value=True):
            self.assertFalse(tg.forward("Timer done"))
            self.away[0] = True
            self.assertTrue(tg.forward("Timer done"))
            self.assertFalse(tg.forward("Timer done"))             # same text twice: once
            self.assertFalse(tg.forward("Your OTP is 482913"))
            self.assertFalse(tg.forward("Copied back: 'Tr0ub4dor&3x!'"))
        self.assertEqual(self.drained(), [(777, "Timer done")])

    def test_match(self):
        for text, op in {"pair my telegram": "pair", "link my Telegram": "pair",
                         "is telegram connected": "status", "telegram status": "status",
                         "unpair telegram": "unpair"}.items():
            self.assertEqual(tg.match(text), ("telegram", {"op": op}), text)
        for text in ("open telegram", "send hi on telegram", "I need to pair my telegram later", ""):
            self.assertIsNone(tg.match(text), text)
        for c in tg.COMMANDS:
            for say in c["say"]:
                self.assertIsNotNone(tg.match(say), say)
        with self.assertRaises(tools.ToolError):
            tg.plan("telegram", {"op": "send"})


class ThreadTests(Base):
    def test_poll_reply_and_stop_fast(self):
        tg._save({"chat_id": 777})
        self.assertTrue(tg.start(self.hooks))
        poll_api, send_api, _side_api = self.apis
        poll_api.updates.put([self.msg("what's next") | {"update_id": 5}])
        end = time.monotonic() + 3
        while not send_api.sent and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(send_api.sent, [(777, "did: what's next")])
        t0 = time.monotonic()
        tg.stop()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertFalse(tg.running())

    def test_errors_back_off_quietly_and_token_never_logged(self):
        def api(token):
            a = FakeApi(token, fail=tg.ApiError(tg.mask(f"OSError: https://api.telegram.org/bot{TOKEN}/getUpdates", TOKEN)))
            self.apis.append(a)
            return a
        tg.enable({}, token=lambda: TOKEN, api=api, clock=lambda: self.t[0])
        with mock.patch.object(tg, "BACKOFF_S", (0.01, 0.01, 0.01)), \
                self.assertLogs(level="DEBUG") as cm:
            tg.start(self.hooks)
            end = time.monotonic() + 2
            while len(self.apis[0].calls) < 4 and time.monotonic() < end:
                time.sleep(0.01)
            tg.stop()
        logs = "\n".join(cm.output)
        self.assertGreaterEqual(len(self.apis[0].calls), 4)
        self.assertEqual(logs.count("can't reach Telegram"), 1)
        self.assertNotIn(TOKEN, logs)
        self.assertNotIn(TOKEN.split(":")[1], logs)

    def test_bad_token_stops(self):
        def api(token):
            a = FakeApi(token, fail=tg.ApiError("Telegram said 401: Unauthorized", code=401))
            self.apis.append(a)
            return a
        tg.enable({}, token=lambda: TOKEN, api=api, clock=lambda: self.t[0])
        tg.start(self.hooks)
        end = time.monotonic() + 2
        while tg._st.get("state") != "bad_token" and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIn("refused the bot token", tg.status())


class ScriptApi(FakeApi):
    """`script`: per method, what each call does in turn (an ApiError is raised, anything
    else returned); when used up, FakeApi's way."""

    def __init__(self, token, script):
        super().__init__(token)
        self.script = script

    def call(self, method, params, timeout):
        todo = self.script.get(method)
        if not todo:
            return super().call(method, params, timeout)
        self.calls.append((method, dict(params)))
        got = todo.pop(0)
        if isinstance(got, Exception):
            raise got
        return got


class OutageTests(Base):
    """2026-12-25, after a name lookup (DNS) outage. Fakes only."""
    DOWN = tg.ApiError("gaierror: getaddrinfo failed")

    def setUp(self):
        super().setUp()
        tg._save({"chat_id": 777})
        tg._st["hooks"] = self.hooks
        for name in ("BACKOFF_S", "SEND_RETRY_S"):
            p = mock.patch.object(tg, name, (0.01, 0.01, 0.01))
            p.start()
            self.addCleanup(p.stop)

    def run_link(self, until, **script):
        def api(token):
            a = ScriptApi(token, script if not self.apis else
                          {"sendMessage": script.get("sendMessage", [])} if len(self.apis) == 1
                          else {})
            self.apis.append(a)
            return a
        tg._x["api"] = api
        self.assertTrue(tg.start(self.hooks))
        end = time.monotonic() + 3
        while not until() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(until())
        tg.stop()

    def test_no_network_at_start_keeps_what_he_sent_since(self):
        before = self.msg("restart jarvis", date=self.now[0] - 30) | {"update_id": 5}
        since = self.msg("pause the music") | {"update_id": 6}
        self.run_link(lambda: self.apis[1].sent, getUpdates=[self.DOWN, self.DOWN, [before, since]])
        self.assertEqual(self.hooks.commands, [("pause the music", "telegram")])
        self.assertEqual(self.apis[0].calls[1][1]["offset"], 0)

    def test_a_reply_waits_for_the_network(self):
        sends = [self.DOWN, tg.ApiError("429", code=429)]
        with self.assertLogs("jarvis.telegram", level="INFO") as cm:
            self.run_link(lambda: len(self.apis) > 1 and self.apis[1].sent,
                          getUpdates=[[], [self.msg("what's next") | {"update_id": 5}]],
                          sendMessage=sends)
        self.assertEqual(self.apis[1].sent, [(777, "did: what's next")])
        self.assertEqual(len(self.hooks.commands), 1)
        self.assertEqual(sum("didn't go" in line for line in cm.output), 1)

    def test_a_reply_whose_answer_is_missing_goes_once(self):
        # 2026-12-25: it arrived, only the answer timed out, and he got it 22 times.
        class Conn:
            sock, sends, down = None, [], []

            def __init__(self, host, timeout=None):
                pass

            def request(self, verb, path, body=None, headers=None):
                if self.down:
                    raise self.down.pop()
                self.sends.append(json.loads(body)["text"])

            def getresponse(self):
                raise TimeoutError("timed out")

            def close(self):
                pass
        with mock.patch.object(tg.http.client, "HTTPSConnection", Conn):
            tg._stop.clear()
            tg._st["send_api"] = tg.Api(TOKEN)
            self.assertTrue(tg._send({"chat_id": 777, "text": "one"}))
            self.assertEqual(Conn.sends, ["one"])
            Conn.down.append(OSError("no network"))          # never went out: tried again
            self.assertTrue(tg._send({"chat_id": 777, "text": "two"}))
        self.assertEqual(Conn.sends, ["one", "two"])

    def test_a_refused_reply_is_not_tried_again(self):
        self.run_link(lambda: len(self.apis) > 1 and self.apis[1].sent,
                      getUpdates=[[], [self.msg("one") | {"update_id": 5},
                                       self.msg("two") | {"update_id": 6}]],
                      sendMessage=[tg.ApiError("Telegram said 400", code=400)])
        self.assertEqual(self.apis[1].sent, [(777, "did: two")])

    def test_a_token_telegram_does_not_know(self):
        self.run_link(lambda: "refused the bot token" in tg.status(),
                      getUpdates=[tg.ApiError("Telegram said 404: Not Found", code=404)])

    def test_late_commands_never_run_and_he_is_told_once(self):
        tg._st["since"] = self.now[0] - 3600
        for text in ("shut down the pc", "allowed allowed"):
            tg.handle(self.msg(text, date=self.now[0] - 900))
        tg.handle(self.msg("from last week", date=self.now[0] - 7200))
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual(self.drained(), [(777, tg.LATE)])

    def test_a_clock_that_is_behind_never_runs_an_old_command(self):
        # The PC says 3 h ago; he sent this an hour ago, so it is dated 2 h ahead.
        old = self.msg("shut down the pc", date=self.now[0] + 7200) | {"update_id": 5}
        self.run_link(lambda: len(self.apis) > 1 and self.apis[1].sent,
                      getUpdates=[self.DOWN, [old]])
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual(self.apis[1].sent, [(777, tg.CLOCK)])
        tg.handle(self.msg("pause the music", date=self.now[0] + 30))    # a small difference is fine
        self.assertEqual(self.hooks.commands, [("pause the music", "telegram")])

    def test_an_edited_message_does_nothing(self):
        tg.handle({"update_id": 2, "edited_message": self.msg("delete it")["message"]})
        self.assertEqual((self.hooks.commands, self.drained()), ([], []))

    def test_videos_get_one_answer(self):
        for key in ("video", "video"):
            m = self.msg(None)
            m["message"][key] = [{"file_id": "f"}]
            tg.handle(m)
        stranger = self.msg(None, chat=666)
        stranger["message"]["photo"] = [{"file_id": "f"}]
        tg.handle(stranger)
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual(self.drained(), [(777, tg.NO_FILES)])

    def test_box_messages_do_not_pile_up_while_replies_are_stuck(self):
        tg._cfg["forward_per_min"] = 100
        self.away[0] = True
        with mock.patch.object(tg, "running", return_value=True):
            sent = [tg.forward(f"Timer {i} is done") for i in range(30)]
        self.assertEqual(sent.count(True), 20)


class FileApi(FakeApi):
    """Also files: `files` is {file_id: (file_path, bytes)}; photos sent are kept in memory."""
    files: dict = {}

    def __init__(self, token):
        super().__init__(token)
        self.photos, self.fail_photo = [], None

    def call(self, method, params, timeout):
        if method == "getFile":
            return {"file_path": self.files[params["file_id"]][0]}
        return super().call(method, params, timeout)

    def download(self, path, timeout=15.0, limit=4_000_000):
        data = next(d for p, d in self.files.values() if p == path)
        if len(data) > limit:
            raise tg.ApiError("file too big")
        return data

    def send_photo(self, chat, jpeg, caption="", timeout=60.0):
        if self.fail_photo:
            raise self.fail_photo
        self.photos.append((chat, caption, jpeg))


class PhoneBase(Base):
    def setUp(self):
        super().setUp()
        tg._save({"chat_id": 777})
        tg._st["hooks"] = self.hooks
        self.api = FileApi(TOKEN)
        tg._st["api"] = self.api

    def say(self, text, **kw):
        tg.handle(self.msg(text, **kw))
        return [t for _, t in self.drained()]


class SlowApp:
    """An app whose commands run until its stop flag is set, as jarvis.app's do."""
    control = _flight = None
    _handle_done = True

    def __init__(self):
        self._cancel, self._busy, self.stops = threading.Event(), threading.Lock(), 0

    def request_stop(self):
        self.stops += 1
        self._cancel.set()


class SlowHooks(Hooks):
    def __init__(self):
        super().__init__()
        self.app, self.began = SlowApp(), threading.Event()

    def run_command(self, text, source, heard=False):
        super().run_command(text, source, heard)
        if text != "slow":
            return f"did: {text}"
        with self.app._busy:
            self.began.set()
            return "was stopped" if self.app._cancel.wait(5) else "ran to its end"


class StopTests(PhoneBase):
    def setUp(self):
        super().setUp()
        self.hooks = tg._st["hooks"] = SlowHooks()

    def until(self, ok):
        end = time.monotonic() + 3
        while not ok() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(ok())

    def test_stop_ends_a_slow_command_and_drops_the_waiting_ones(self):
        for word in ("stop", "Ruko!", "terminate"):
            with self.subTest(word):
                self.hooks = SlowHooks()
                self.apis.clear()
                tg.start(self.hooks)
                poll, send = self.apis[0], self.apis[1]
                poll.updates.put([self.msg("slow") | {"update_id": 5}, self.msg("open youtube") | {"update_id": 6}])
                self.assertTrue(self.hooks.began.wait(3))
                poll.updates.put([self.msg("stop", chat=666) | {"update_id": 7}])     # a stranger
                forwarded = self.msg("stop") | {"update_id": 8}
                forwarded["message"]["forward_origin"] = {"type": "user"}
                poll.updates.put([forwarded])
                self.until(lambda: (777, tg.NOT_TYPED) in send.sent)
                self.assertEqual(self.hooks.app.stops, 0)
                poll.updates.put([self.msg(word) | {"update_id": 9}])
                said = (777, "Stopping what's running. 1 waiting command won't run.")
                # two threads reply, in either order
                self.until(lambda: said in send.sent and (777, "was stopped") in send.sent)
                self.until(lambda: not self.hooks.app._cancel.is_set())     # the next one isn't stopped
                poll.updates.put([self.msg("pause the music") | {"update_id": 10}])
                self.until(lambda: (777, "did: pause the music") in send.sent)
                self.assertEqual([t for t, _ in self.hooks.commands], ["slow", "pause the music"])
                tg.stop()

    def test_nothing_runs(self):
        self.assertEqual(self.say("terminate"), ["Nothing is running."])
        self.assertEqual(self.say("stop"), ["did: stop"])            # pauses what plays, as before
        self.assertEqual(self.say("stop the music"), ["did: stop the music"])
        self.assertEqual(self.hooks.app.stops, 0)

    def test_a_command_at_the_pc_and_a_waiting_question(self):
        self.hooks._pending_delete = {"text": "delete it"}
        self.assertEqual(self.say("stop"), ["Stopped. What I asked you about won't be done."])
        self.assertIsNone(self.hooks._pending_delete)
        self.hooks.app._handle_done = False
        with self.hooks.app._busy:
            self.assertEqual(self.say("ruko"), ["Stopping what's running."])
        self.assertEqual(self.hooks.app.stops, 1)

    def test_a_stop_before_the_command_began(self):
        def work():
            self.assertFalse(tg.stopped())
            tg._here.job["stop"] = True
            self.assertTrue(tg.stopped())
            tg._run_and_reply(777, "open youtube", self.t[0])
        tg._go("run", 777, work)
        self.assertEqual(self.hooks.commands, [])
        self.assertFalse(tg.stopped())

    def test_the_app_side_asks_after_clearing_the_flag(self):
        from jarvis import apphooks
        app = SlowApp()
        app._decide_words = mock.Mock(side_effect=AssertionError("it ran"))
        with mock.patch.object(tg, "stopped", return_value=True):
            self.assertEqual(apphooks.AppHooks(app)._run_remote("open youtube"), "Stopped.")
        self.assertFalse(app._busy.locked())


class StatusTests(PhoneBase):
    def setUp(self):
        super().setUp()
        log_file = Path(self.tmp.name) / "jarvis.log"
        log_file.write_text("2026-12-25 09:15:01,100 ERROR secret words\n"
                            "2026-12-25 10:00:00,100 INFO fine\n", encoding="utf-8")
        tg._x.update(playing=lambda: ["Netflix in Brave"], timers=lambda: ["timer, 4 min left"],
                     battery=lambda: "", disks=lambda: ["C: 50 GB"], log_file=lambda: log_file)

    def test_one_reply(self):
        self.assertEqual(self.say("Status"), [
            "Running, nothing in progress.\nPlaying: Netflix in Brave\nTimers: timer, 4 min left\n"
            "Last error: 25 Dec 09:15\nFree disk: C: 50 GB"])
        self.assertEqual(self.hooks.commands, [])

    def test_a_part_that_fails_and_a_battery(self):
        tg._x.update(playing=mock.Mock(side_effect=RuntimeError("x")), battery=lambda: "80%")
        got = self.say("status")[0]
        self.assertIn("Playing: can't tell", got)
        self.assertIn("Battery: 80%", got)

    def test_busy_at_the_pc_and_a_stranger(self):
        self.hooks.app = SlowApp()
        self.hooks.app._handle_done = False
        with self.hooks.app._busy:
            self.assertIn("Busy with a command at the PC.", self.say("status")[0])
        self.assertEqual(self.say("status", chat=666), [])

    def test_no_private_titles_or_reminder_words(self):
        from jarvis import media, timers
        ss = [media.Session("Brave", "Playing", "WhatsApp voice message", "Mom"),
              media.Session("Spotify.exe", "Paused", "Song", "Band")]
        with mock.patch.object(media, "shared", return_value=mock.Mock(sessions=lambda: ss)):
            self.assertEqual(tg._playing_real(), ["a video in Brave"])
        due = [{"kind": "reminder", "name": "", "text": "call the doctor", "end": 1_800_000_000.0}]
        with mock.patch.object(timers, "active", return_value=due):
            self.assertRegex(tg._timers_real()[0], r"^reminder at [\d:]+ ?\w*$")


class ScreenshotTests(PhoneBase):
    def setUp(self):
        super().setUp()
        import numpy as np
        self.taken, self.windows, self.locked = [], [("brave.exe", "YouTube - Brave")], [False]

        def capture(rect):
            self.taken.append(rect)
            return np.zeros((4, 6, 3), np.uint8)
        tg._x.update(capture=capture, windows=lambda: self.windows, locked=lambda: self.locked[0],
                     monitors=lambda: [{"number": 1, "rect": (0, 0, 6, 4), "name": "left"},
                                       {"number": 2, "rect": (6, 0, 12, 4), "name": "right"}])

    def test_all_screens_and_one(self):
        self.assertEqual(self.say("Send me a screenshot"), [])
        self.assertEqual([(c, n) for c, n, _ in self.api.photos], [(777, "Screen 1"), (777, "Screen 2")])
        self.assertTrue(all(j.startswith(b"\xff\xd8") for _, _, j in self.api.photos))
        for words in ("send me a screenshot of screen 2", "send a screenshot of the second screen."):
            self.taken.clear()
            self.say(words)
            self.assertEqual(self.taken, [(6, 0, 12, 4)])
        self.assertEqual(self.hooks.commands, [])
        self.assertEqual([f.name for f in Path(self.tmp.name).iterdir()], ["telegram.json"])   # no file

    def test_no_such_screen(self):
        self.assertEqual(len(self.say("send me a screenshot of screen 4")), 1)
        self.assertEqual((self.taken, self.api.photos), ([], []))

    def test_refused_while_something_private_shows(self):
        for exe, title in (("1password.exe", ""), ("brave.exe", "Vaults | Bitwarden Web - Brave"),
                           ("brave.exe", "Password Manager - Brave"), ("pythonw.exe", "Jarvis: save a password")):
            self.windows[:] = [(exe, title)]
            self.assertIn("password manager", self.say("send me a screenshot")[0])
        self.windows[:] = []
        self.locked[0] = True
        self.assertIn("locked", self.say("send me a screenshot")[0])
        self.locked[0] = False
        tg._x["windows"] = mock.Mock(side_effect=OSError)
        self.assertIn("can't tell", self.say("send me a screenshot")[0])
        self.assertEqual((self.taken, self.api.photos), ([], []))

    def test_a_password_manager_that_opens_meanwhile(self):
        was = tg._x["capture"]
        tg._x["capture"] = lambda rect: (self.windows.append(("keepassxc.exe", "")), was(rect))[1]
        self.assertIn("password manager", self.say("send me a screenshot")[0])
        self.assertEqual(self.api.photos, [])

    def test_only_his_own_words(self):
        self.assertEqual(self.say("send me a screenshot", chat=666), [])
        m = self.msg("send me a screenshot")
        m["message"]["forward_from"] = {"id": 1}
        tg.handle(m)
        self.say("send me a screenshot", kind="group")
        self.say("send a screenshot to mom")
        self.assertEqual((self.taken, self.api.photos), ([], []))

    def test_a_photo_that_does_not_go(self):
        self.api.fail_photo = tg.ApiError("timed out", sent=True)
        self.assertIn("ask again", self.say("send me a screenshot")[0])

    def test_the_real_request_is_a_photo_from_memory(self):
        api, seen = tg.Api(TOKEN), []
        with mock.patch.object(api, "_exchange", side_effect=lambda *a, **k: seen.append(a) or (200, b'{"ok": true}')):
            api.send_photo(777, b"\xff\xd8JPEG", "Screen 1")
        verb, path, body, headers, _ = seen[0]
        self.assertTrue(verb == "POST" and path.endswith("/sendPhoto"))
        edge = headers["Content-Type"].split("boundary=")[1].encode()
        self.assertEqual(body.count(b"--" + edge), 4)
        self.assertIn(b'name="chat_id"\r\n\r\n777\r\n', body)
        self.assertIn(b"\r\n\r\n\xff\xd8JPEG\r\n", body)


class FileTests(PhoneBase):
    def setUp(self):
        super().setUp()
        self.down = Path(self.tmp.name) / "Downloads"
        tg._x["downloads"] = lambda: self.down
        self.api.files = {"d": ("documents/file_1.pdf", b"PDF"), "s": ("photos/small.jpg", b"s"),
                          "l": ("photos/large.jpg", b"large")}

    def send(self, chat=777, **parts):
        m = self.msg(None, chat=chat)
        m["message"].update(parts)
        tg.handle(m)
        return [t for _, t in self.drained()]

    def saved(self):
        return {f.name: f.read_bytes() for f in (self.down / "Phone").glob("*")}

    def test_a_document_never_overwrites_and_its_caption_never_runs(self):
        doc = {"file_id": "d", "file_name": "notes.pdf"}
        self.assertEqual(self.send(document=doc), ["Saved in Downloads\\Phone: notes.pdf"])
        self.api.files["d"] = ("documents/file_2.pdf", b"other")
        got = self.send(document=doc, caption="shut down the pc")
        self.assertIn("notes (2).pdf", got[0])
        self.assertEqual(self.saved(), {"notes.pdf": b"PDF", "notes (2).pdf": b"other"})
        self.assertEqual(self.hooks.commands, [])

    def test_a_photo_in_its_largest_size(self):
        self.send(photo=[{"file_id": "s"}, {"file_id": "l"}])
        (name, data), = self.saved().items()
        self.assertRegex(name, r"^Photo [\d-]+ [\d-]+\.jpg$")
        self.assertEqual(data, b"large")

    def test_names_cannot_leave_the_folder(self):
        for bad, good in (("../../evil.bat", "evil.bat"), ("C:\\Windows\\a.txt", "a.txt"), ("a.txt:hidden", "a.txt_hidden"),
                          ("CON.txt", "_CON.txt"), ("..", "file"), ("", "file"), ("x.pdf. . ", "x.pdf"),
                          ("photo\u202egpj.exe", "photogpj.exe"), ("a\x00b?.txt", "ab_.txt")):
            self.assertEqual(tg.safe_name(bad), good)
        self.assertLessEqual(len(tg.safe_name("x" * 500 + ".pdf")), 125)
        self.send(document={"file_id": "d", "file_name": "..\\..\\up.pdf"})
        self.assertEqual(self.saved(), {"up.pdf": b"PDF"})

    def test_refused(self):
        big = {"file_id": "d", "file_name": "big.zip", "file_size": tg.FILE_MAX + 1}
        self.assertIn("20 MB", self.send(document=big)[0])
        with mock.patch.object(tg, "FILE_MAX", 2):           # Telegram gave no size
            self.assertIn("20 MB", self.send(document={"file_id": "d", "file_name": "big.zip"})[0])
        doc = {"file_id": "d", "file_name": "a.pdf"}
        self.assertEqual(self.send(document=doc, forward_origin={"type": "user"}), [tg.NOT_TYPED])
        self.assertEqual(self.send(chat=666, document=doc), [])
        self.assertFalse(self.down.exists())

    def test_a_failed_write_leaves_nothing(self):
        real = open

        def full(path, *a, **k):
            f = real(path, *a, **k)
            if "xb" in a:
                f.close()
            return f
        with mock.patch("builtins.open", full):
            self.assertIn("couldn't save", self.send(document={"file_id": "d", "file_name": "a.pdf"})[0])
        self.assertEqual(self.saved(), {})


class RealApiMaskTests(unittest.TestCase):
    def test_errors_from_the_real_transport_are_masked(self):
        class Conn:
            def __init__(self, host, timeout):
                self.sock = None

            def request(self, method, path, body=None, headers=None):
                raise OSError(f"cannot reach {path}")

            def close(self):
                pass
        with mock.patch.object(tg.http.client, "HTTPSConnection", Conn):
            api = tg.Api(TOKEN)
            with self.assertRaises(tg.ApiError) as cm:
                api.call("getUpdates", {}, 1)
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertNotIn(TOKEN.split(":")[1], str(cm.exception))
        self.assertIsNone(cm.exception.__cause__)
        self.assertNotIn(TOKEN, repr(api.__dict__.get("_conn")))

    def test_read_token_shape(self):
        with mock.patch.dict(tg.os.environ, {tg.TOKEN_VAR: "nonsense"}), \
                mock.patch.object(tg, "_user_env", return_value=""):
            self.assertEqual(tg.read_token(), "")
        with mock.patch.dict(tg.os.environ, {tg.TOKEN_VAR: TOKEN}):
            self.assertEqual(tg.read_token(), TOKEN)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
