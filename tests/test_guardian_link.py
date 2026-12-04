"""Jarvis reads the Guardian (sub-agent 01, design note): "what's next", "what's on
my plate today", "what did the Guardian do today" -> its answer in the box, read-only.

Fakes only: a temp state.json and ledger (never the owner's real Guardian folder), a fake
requests.get (no network, not even localhost), fixed clocks, a fake app (no mic, no
models, no Claude, no windows).
"""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jarvis import brain, commands, guardian

from test_stress_helpers import FakeBrain, make_app, quiet_logs

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 19, 15, 0, tzinfo=IST)
SURE_META = {"stock": 0.5, "personal": 0.99, "voice": 0.7, "echo": "voice", "strong": True,
             "unsure": False}
UNSURE_META = dict(SURE_META, stock=0.03, unsure=True)


def task(title, due=None, prio="P2", status="open", slot=None):
    return {"id": title[:8], "title": title, "source": "gtasks", "priority": prio,
            "status": status, "due": due, "slot": {"start": slot[0], "end": slot[1],
                                                   "label": ""} if slot else None}


def state(tasks, errors=None, mail=None, generated=NOW, scanned=0):
    return {"version": 2, "generated_at": generated.isoformat(),
            "agent": {"status": "Waiting for Outlook" if errors else "Watching",
                      "last_sync": generated.isoformat(), "errors": errors or {}},
            "kpis": {"mail_scanned": scanned}, "tasks": tasks, "mail": mail or []}


REAL_LIKE = state([
    task("Vikram", "2026-10-12", "P1", "overdue"),                  # stale
    task("Krishna Rao (JM Financial MD) - after 4pm", "2026-10-14", "P1", "overdue"),
    task("incedo", "2026-11-18", "P1", "overdue"),
    task("L2 scholarship", "2026-11-20", "P1"),
    task("Ashrut bill split", "2026-11-21"),
    task("quiz prep"),
    task("________________", prio="P3"),                            # a separator line
    task("Google test", "2025-04-22", status="done"),
], errors={"calendar": "Planning paused until Outlook is linked"})


class FakeResponse:
    def __init__(self, body, code=200):
        self.body, self.status_code = body, code

    def json(self):
        return self.body


class Case(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis_guardian_"))
        self.state_file = self.tmp / "state.json"
        self.ledger_file = self.tmp / "events.jsonl"
        self.calls = []
        self.served = None                  # None = the service is down

    def tearDown(self):
        guardian.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        if self.served is None:
            raise ConnectionError("refused")
        return FakeResponse(self.served)

    def on(self, served=None, saved=None, events=()):
        self.served = served
        if saved is not None:
            self.state_file.write_text(json.dumps(saved), encoding="utf-8")
        self.ledger_file.write_text("".join(json.dumps(e) + "\n" for e in events),
                                    encoding="utf-8")
        guardian.enable({"state_file": str(self.state_file),
                         "ledger_file": str(self.ledger_file)}, get=self.fake_get)


# ---- the words -------------------------------------------------------------------------

class PhraseTest(unittest.TestCase):
    NEXT = ["What's next?", "Hey Jarvis, what's next", "whats next", "what is next for me",
            "what's up next", "what's my next task", "what is the next thing on my list",
            "what should I do next", "what should i work on now", "ab kya karna hai",
            "what’s next"]
    TODAY = ["What's on my plate today?", "what's on my plate", "what do I have today",
             "what do i have to do today", "what's due today", "what's pending",
             "what are my tasks for today", "how many tasks are overdue",
             "what's on my to-do list", "what's my plan for today", "aaj kya karna hai",
             "aaj ka plan", "check the guardian", "what's overdue"]
    LOG = ["What did the Guardian do today?", "what has the guardian done so far",
           "guardian status", "show me the guardian log", "what's the guardian been up to",
           "how's the guardian doing", "Hey Jarvis, give me the guardian's report"]
    NO = ["what's next on netflix", "play the next episode", "next song", "what's the next "
          "episode", "what's on my screen", "what's my plan for the weekend trip", "open "
          "google tasks", "what's the weather today", "play what's next", "what is "
          "cloud computing", "what's on my spotify list", "skip to the next one",
          "what's playing", "what's the plan", "open the guardian dashboard",
          "how much have we spent", "pause the video"]

    def test_each_kind_works_while_the_model_decides_everything(self):
        for kind, said in [("next", s) for s in self.NEXT] + \
                [("today", s) for s in self.TODAY] + [("log", s) for s in self.LOG]:
            self.assertEqual(commands.match(said, "model"), ("guardian", {"ask": kind}), said)

    def test_other_talk_is_left_alone(self):
        for said in self.NO:
            for mode in ("model", "rules"):
                m = commands.match(said, mode)
                self.assertFalse(m and m[0] == "guardian", (said, mode))

    def test_it_is_the_ninth_always_on_rule(self):
        self.assertEqual(commands.SAFETY_RULES, 11)
        rx, build = commands._COMPILED[8]
        self.assertTrue(rx.match(commands.normalize("what's on my plate today")))
        self.assertEqual(commands.match("how much is local now", "model"),
                         ("local_progress", {}))


class AsksTest(unittest.TestCase):
    """The brain's after-check: other wordings Claude routed elsewhere."""
    YES = {"How many of my tasks are overdue?": "today", "Tell me my deadlines.": "today",
           "Is there anything due today?": "today", "What's the next task on my list?":
           "next", "Anything new from the Guardian?": "today",
           "What did the guardian handle this morning?": "log",
           "Do I have any tasks pending?": "today", "mere tasks kitne pending hai": "today"}
    NO = ["Open my Google Tasks.", "Play the next episode.", "Show my tasks.",
          "Open the Guardian dashboard.", "Restart the guardian.", "What's on YouTube?",
          "My tasks are boring.", "Email my tasks to Rohan.", "What's the weather?",
          "Play my focus playlist on Spotify.", "Search for task managers."]

    def test_yes(self):
        for said, kind in self.YES.items():
            self.assertEqual(guardian.asks(said), kind, said)

    def test_no(self):
        for said in self.NO:
            self.assertIsNone(guardian.asks(said), said)

    def test_sanity_check_routes_a_tasks_question_to_the_guardian(self):
        quiet_logs(self)
        got = brain.sanity_check("How many of my tasks are overdue?", "web_search",
                                 {"query": "overdue tasks"})
        self.assertEqual(got, ("guardian", {"ask": "today"}))
        got = brain.sanity_check("What did the Guardian do today?", "answer",
                                 {"text": "I don't have access to that."})
        self.assertEqual(got, ("guardian", {"ask": "log"}))

    def test_never_over_an_answer_or_another_choice(self):
        quiet_logs(self)
        got = brain.sanity_check("How many of my tasks are overdue?", "web_search",
                                 {"query": "overdue tasks"}, answering=True)
        self.assertNotEqual(got[0], "guardian")
        got = brain.sanity_check("Open my Google Tasks.", "open_app", {"name": "Google Tasks"})
        self.assertNotEqual(got[0], "guardian")
        got = brain.sanity_check("Hmm.", "ignore", {})
        self.assertEqual(got, ("ignore", {}))


# ---- the answers -----------------------------------------------------------------------

class AnswerTest(Case):
    def test_off_until_enabled(self):
        self.assertEqual(guardian.answer("next", NOW), guardian.OFF)
        self.assertEqual(self.calls, [])

    def test_next_with_no_blocks_says_outlook_and_skips_stale(self):
        self.on(served=REAL_LIKE)
        text = guardian.answer("next", NOW)
        lines = text.splitlines()
        self.assertEqual(lines[0], "Up next: incedo (P1, overdue since yesterday).")
        self.assertEqual(lines[1], "After that: L2 scholarship (P1, due tomorrow).")
        self.assertIn("planning waits for Outlook", text)
        self.assertIn("2 stale items to reschedule or close.", text)
        self.assertNotIn("Vikram", text)
        self.assertEqual(self.calls[0][0], "http://127.0.0.1:8781/api/state")
        self.assertEqual(self.calls[0][2], 1.5)

    def test_next_names_the_booked_block_first(self):
        s = dict(REAL_LIKE, tasks=REAL_LIKE["tasks"] + [
            task("Book the case interview slot", "2026-11-19", "P1",
                 slot=("2026-11-19T15:30:00+05:30", "2026-11-19T15:50:00+05:30"))])
        self.on(served=s)
        lines = guardian.answer("next", NOW).splitlines()
        self.assertEqual(lines[0], "Next block: Book the case interview slot, 15:30–15:50.")
        self.assertEqual(lines[1], "Then: incedo (P1, overdue since yesterday).")
        self.assertFalse(any("Outlook" in x for x in lines))

    def test_a_block_under_way_is_now(self):
        s = state([task("Deck review", "2026-11-19", "P1",
                        slot=("2026-11-19T14:45:00+05:30", "2026-11-19T15:30:00+05:30")),
                   task("quiz prep")])
        self.on(served=s)
        lines = guardian.answer("next", NOW).splitlines()
        self.assertEqual(lines[0], "Now: Deck review, until 15:30.")
        self.assertEqual(lines[1], "Then: quiz prep (P2).")

    def test_today(self):
        mail = [{"from": "Placement Cell", "subject": "Shortlist for Friday", "important": True}]
        s = dict(REAL_LIKE, mail=mail)
        s["tasks"] = s["tasks"] + [task("Submit form", "2026-11-19", "P1")]
        self.on(served=s)
        lines = guardian.answer("today", NOW).splitlines()
        self.assertEqual(lines[0], "Thu 19 Nov: 1 due today, 1 overdue, 1 due tomorrow.")
        self.assertEqual(lines[1], "Top P1s: incedo (overdue since yesterday) · Submit form "
                                   "(due today) · L2 scholarship (due tomorrow).")
        self.assertEqual(lines[3], 'Mail that needs you: 1 (latest: Placement Cell, '
                                   '"Shortlist for Friday").')
        self.assertEqual(lines[-1], "7 open · 2 stale (to reschedule or close).")

    def test_the_log_tells_only_real_guardian_lines_of_that_day(self):
        events = [
            {"ts": "2026-11-19T09:10:00+05:30", "agent": "guardian", "kind": "ping",
             "title": "Made up", "detail": "", "channels": ["popup"], "origin": "backfill"},
            {"ts": "2026-11-18T15:10:00+05:30", "agent": "guardian", "kind": "done",
             "title": "Yesterday", "channels": [], "origin": "live"},
            {"ts": "2026-11-19T14:52:00+05:30", "agent": "other", "kind": "ping",
             "title": "Not the Guardian", "channels": ["phone"], "origin": "live"},
            {"ts": "2026-11-19T14:50:00+05:30", "agent": "guardian", "kind": "task",
             "title": "Reply to the placement cell", "detail": "From Outlook mail",
             "channels": [], "origin": "live"},
            {"ts": "2026-11-19T14:55:00+05:30", "agent": "guardian", "kind": "ping",
             "title": "Reply to the placement cell", "detail": "Up next · 15:00",
             "channels": ["popup", "phone"], "origin": "live"},
        ]
        self.on(served=REAL_LIKE, events=events)
        lines = guardian.answer("log", NOW).splitlines()
        self.assertEqual(lines[0], "The Guardian today: 1 ping, 1 thing handled.")
        self.assertEqual(lines[1], "14:55 Pinged you: Reply to the placement cell "
                                   "(Up next · 15:00)")
        self.assertEqual(lines[2], "14:50 New task: Reply to the placement cell "
                                   "(From Outlook mail)")
        self.assertIn("Watching 6 open tasks, last check 15:00 · Waiting for Outlook.",
                      lines[3])
        self.assertNotIn("Made up", "\n".join(lines))

    def test_nothing_logged_yet(self):
        self.on(served=REAL_LIKE)
        self.assertEqual(guardian.answer("log", NOW).splitlines()[0],
                         "Nothing logged by the Guardian yet today.")

    def test_service_down_reads_the_last_save(self):
        self.on(served=None, saved=REAL_LIKE)
        text = guardian.answer("next", NOW)
        self.assertTrue(text.startswith("Up next: incedo"))
        self.assertNotIn("isn't answering", text)            # saved just now
        self.on(served=None, saved=state(REAL_LIKE["tasks"],
                                         generated=NOW - timedelta(hours=2)))
        self.assertTrue(guardian.answer("today", NOW).endswith(
            "The Guardian isn't answering; this is from its last save at 13:00."))

    def test_nothing_at_all(self):
        self.on(served=None)
        self.assertEqual(guardian.answer("next", NOW), guardian.NOT_FOUND)
        self.assertEqual(guardian.answer("log", NOW), "Nothing logged by the Guardian yet "
                                                      "today.")

    def test_a_bad_answer_from_the_service_falls_back(self):
        self.on(served={"error": "route"}, saved=REAL_LIKE)
        self.assertTrue(guardian.answer("next", NOW).startswith("Up next: incedo"))

    def test_long_titles_never_get_an_ellipsis(self):
        t = ("Re-invite withdrawn mid-tier IB folks: o3 (Harshita Agrawal, Devesh "
             "Mundhra, Bhumik L, Kush Tated), IndigoEdge (Derick Saldanha)")
        self.assertEqual(guardian.short_title(t), "Re-invite withdrawn mid-tier IB folks")
        long = " ".join(["word"] * 30)
        self.assertNotIn("…", guardian.short_title(long))
        self.assertLessEqual(len(guardian.short_title(long)), 60)
        self.assertEqual(guardian.short_title("incedo"), "incedo")

    def test_plan(self):
        self.on(served=REAL_LIKE)
        self.assertIsNone(guardian.plan("spend", {}))
        p = guardian.plan("guardian", {"ask": "nonsense"})
        self.assertEqual(p.label, "Guardian  ·  on your plate today")
        with mock.patch.object(guardian, "datetime", wraps=datetime) as dt:
            dt.now.return_value = NOW
            self.assertIn("Top P1s", p.run())


# ---- the app ---------------------------------------------------------------------------

class AppTest(Case):
    def app(self, brain_=None):
        a = make_app(self.tmp, brain=brain_)
        a._flash = mock.Mock()
        return a

    def logged(self):
        p = self.tmp / "command_log.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]

    def test_the_box_shows_the_answer_in_full_without_the_model(self):
        self.on(served=REAL_LIKE)
        brain_ = FakeBrain()
        a = self.app(brain_)
        with mock.patch.object(guardian, "answer", return_value="Up next: incedo.") as ans:
            a.handle("Hey Jarvis, what's next?", dict(SURE_META))
        self.assertEqual(brain_.calls, 0)
        ans.assert_called_once_with("next")
        a._flash.assert_called_once_with("Up next: incedo.", reading=True, full=True)
        row = self.logged()[-1]
        self.assertEqual((row["tool"], row["source"]), ("guardian", "rule"))

    def test_quiet_after_an_unsure_wake(self):
        self.on(served=REAL_LIKE)
        a = self.app()
        a.handle("what's on my plate today", dict(UNSURE_META))
        a._flash.assert_not_called()
        row = self.logged()[-1]
        self.assertEqual((row["tool"], row["model_said"]),
                         ("ignore", ["guardian", {"ask": "today"}]))

    def test_the_model_path_reaches_it_too(self):
        self.on(served=REAL_LIKE)
        brain_ = FakeBrain(("guardian", {"ask": "today"}))
        a = self.app(brain_)
        a.handle("Tell me my deadlines.", dict(SURE_META))
        self.assertEqual(brain_.calls, 1)
        text = a._flash.call_args[0][0]
        self.assertTrue(text.startswith("Thu") or "due" in text, text)
        self.assertEqual(self.logged()[-1]["tool"], "guardian")


# ---- adding a task by voice (design note) ------------------------------------------

class WhenTest(unittest.TestCase):
    """His words -> a due date / time, IST, NOW = Thu 19 Nov 2026 15:00."""
    CASES = {
        "": None, "tomorrow": "2026-11-20", "Friday 5 pm": "2026-11-20T17:00:00+05:30",
        "in 2 hours": "2026-11-19T17:00:00+05:30", "in half an hour":
        "2026-11-19T15:30:00+05:30", "by the 25th": "2026-11-25", "20 November":
        "2026-11-20", "Nov 25 at 10 am": "2026-11-25T10:00:00+05:30", "next thursday":
        "2026-11-26", "thursday": "2026-11-19", "tonight": "2026-11-19T21:00:00+05:30",
        "at 9": "2026-11-20T09:00:00+05:30", "at 5": "2026-11-19T17:00:00+05:30",
        "tomorrow morning at 8": "2026-11-20T08:00:00+05:30", "20/11": "2026-11-20",
        "25/12/2026 18:30": "2026-12-25T18:30:00+05:30", "end of the week": "2026-11-22",
        "this weekend": "2026-11-21", "next week": "2026-11-23", "kal shaam 6 baje":
        "2026-11-20T18:00:00+05:30", "5.30 pm": "2026-11-19T17:30:00+05:30",
        "by 5.": "2026-11-19T17:00:00+05:30", "in 3 days": "2026-11-22",
        "day after tomorrow": "2026-11-21", "2026-12-01": "2026-12-01", "eod":
        "2026-11-19", "noon tomorrow": "2026-11-20T12:00:00+05:30", "6 o'clock":
        "2026-11-19T18:00:00+05:30", "on the 2nd": "2026-12-02", "by Monday": "2026-11-23",
        "15 jan": "2027-01-15"}

    def test_each(self):
        for said, due in self.CASES.items():
            got, label, ok = guardian.resolve_when(said, NOW)
            self.assertEqual(got, due, said)
            self.assertTrue(ok, said)

    def test_words_that_are_no_time(self):
        self.assertEqual(guardian.resolve_when("after the meeting", NOW), (None, "", False))

    def test_labels(self):
        self.assertEqual(guardian.resolve_when("Friday 5 pm", NOW)[1], "tomorrow 17:00")
        self.assertEqual(guardian.resolve_when("by Monday", NOW)[1], "Mon")
        self.assertEqual(guardian.resolve_when("next thursday", NOW)[1], "Thu 26 Nov")


class AddsTest(unittest.TestCase):
    YES = {"Add a task to call Vikram on Friday at 5.": ("Call Vikram", "on Friday at 5"),
           "Hey Jarvis, remind me to submit the L2 form tomorrow":
               ("Submit the L2 form", "tomorrow"),
           "Put the bill split on my to-do list.": ("The bill split", ""),
           "Set up a task for the Z47 note by the 25th": ("The Z47 note", "by the 25th"),
           "Add buy milk to my tasks for tomorrow": ("Buy milk", "for tomorrow"),
           "Can you add a task: revise DCF in 2 hours": ("Revise DCF", "in 2 hours"),
           "Create a reminder to call mom tonight": ("Call mom", "tonight")}
    NO = ["Add a task.", "add Spotify to my list", "What's on my plate?", "Play the next song",
          "add this song to my liked songs", "Open Google Tasks.", "Tell Rohan to add me."]

    def test_yes(self):
        for said, (title, when) in self.YES.items():
            self.assertEqual(guardian.adds(said), {"title": title, "when": when}, said)
            self.assertIsNone(guardian.asks(said), said)        # never read as a question

    def test_no(self):
        for said in self.NO:
            self.assertIsNone(guardian.adds(said), said)

    def test_sanity_check_turns_a_refusal_into_the_task(self):
        quiet_logs(self)
        got = brain.sanity_check("Add a task to call Vikram on Friday at 5.", "answer",
                                 {"text": "I can't set up tasks yet."})
        self.assertEqual(got, ("add_task", {"title": "Call Vikram", "when": "on Friday at 5"}))
        got = brain.sanity_check("Add a task to call Vikram on Friday at 5.", "answer",
                                 {"text": "Which day?"}, answering=True)
        self.assertNotEqual(got[0], "add_task")

    def test_the_model_s_own_choice_is_kept(self):
        quiet_logs(self)
        args = {"title": "Call Vikram", "when": "Friday 5 pm"}
        self.assertEqual(brain.sanity_check("Add a task to call Vikram on Friday at 5 pm.",
                                            "add_task", dict(args)), ("add_task", args))

    def test_the_action_is_offered_and_checked(self):
        from jarvis import tools
        spec = tools.SPEC_BY_NAME["add_task"]
        self.assertFalse(spec.get("internal"))
        self.assertEqual(tools.validate("add_task", {"title": " Call Vikram ", "when": "",
                                                     "minutes": 9999}),
                         {"title": "Call Vikram", "minutes": 600})
        with self.assertRaises(tools.ToolError):
            tools.validate("add_task", {"when": "tomorrow"})


OK_REPLY = {"ok": True, "task_id": "abc", "title": "Call Vikram",
            "due": "2026-11-20T17:00:00+05:30", "google_task": True,
            "slot": {"start": "2026-11-19T16:30:00+05:30", "end": "2026-11-19T17:00:00+05:30"},
            "calendar": "google", "note": None}


class PostCase(Case):
    def fake_post(self, url, json=None, timeout=None):
        self.posts.append((url, json, timeout))
        if self.post_reply is None:
            raise ConnectionError("refused")
        code, body = self.post_reply
        return FakeResponse(body, code)

    def on_post(self, reply=(200, OK_REPLY), cfg=None):
        self.posts, self.post_reply = [], reply
        guardian.enable(dict({"state_file": str(self.state_file),
                              "ledger_file": str(self.ledger_file)}, **(cfg or {})),
                        get=self.fake_get, post=self.fake_post)


class AddTaskTest(PostCase):
    def test_added_and_booked(self):
        self.on_post()
        text = guardian.add_task("Call Vikram", "Friday 5 pm", None, "p1", now=NOW)
        self.assertEqual(text, "Added to Google Tasks: Call Vikram · due tomorrow 17:00 · "
                               "booked today 16:30–17:00 in Google Calendar.")
        url, body, timeout = self.posts[0]
        self.assertEqual(url, "http://127.0.0.1:8781/api/task/new")
        self.assertEqual(body, {"title": "Call Vikram", "due": "2026-11-20T17:00:00+05:30",
                                "notes": None, "minutes": None, "priority": "P1",
                                "via": "jarvis"})
        self.assertEqual(timeout, guardian.ADD_TIMEOUT_S)

    def test_never_pretends(self):
        self.on_post(reply=None)
        self.assertEqual(guardian.add_task("Call Vikram", "tomorrow", now=NOW),
                         guardian.NO_GUARDIAN)
        self.on_post(reply=(500, {}))
        self.assertEqual(guardian.add_task("Call Vikram", now=NOW), guardian.NO_GUARDIAN)
        self.on_post(reply=(400, {"ok": False, "error": "title missing"}))
        self.assertEqual(guardian.add_task("Call Vikram", now=NOW),
                         "The Guardian didn't add it: title missing.")
        guardian.disable()
        self.assertEqual(guardian.add_task("Call Vikram", now=NOW), guardian.OFF)

    def test_what_did_not_happen_is_said(self):
        self.on_post(reply=(200, dict(OK_REPLY, due="2026-11-20", google_task=False,
                                      slot=None, calendar=None,
                                      note="Calendar not linked yet")))
        text = guardian.add_task("Call Vikram", "tomorrow", now=NOW)
        self.assertEqual(text.splitlines(), [
            "Added: Call Vikram · due tomorrow · no calendar block yet.",
            "It's in the Guardian's list, but not in Google Tasks yet.",
            "Calendar not linked yet."])
        # Today's live answer (Guardian 15:5x): in Google Tasks, no calendar linked yet.
        self.on_post(reply=(200, dict(OK_REPLY, due="2026-11-20", slot=None, calendar=None,
                                      note="Planning paused until a calendar is linked")))
        self.assertEqual(guardian.add_task("Call Vikram", "tomorrow", now=NOW).splitlines(), [
            "Added to Google Tasks: Call Vikram · due tomorrow · no calendar block yet.",
            "Planning paused until a calendar is linked."])

    def test_words_that_are_no_time_are_said(self):
        self.on_post(reply=(200, dict(OK_REPLY, due=None, slot=None)))
        text = guardian.add_task("Call Vikram", "after the meeting", now=NOW)
        self.assertIsNone(self.posts[0][1]["due"])
        self.assertTrue(text.endswith('I couldn\'t read "after the meeting" as a time, so it '
                                      'has no due date.'))

    def test_the_plan_asks_first_then_adds_once(self):
        from jarvis.tools import Confirm, Question
        self.on_post()
        p = guardian.add_plan("Call Vikram", "Friday 5 pm", confirm=True)
        c = p.run()
        self.assertIsInstance(c, Confirm)
        self.assertTrue(c.question.startswith('Add "Call Vikram" to your tasks, due '))
        self.assertEqual(self.posts, [])                       # nothing before his OK
        self.assertTrue(c.resume().startswith("Added to Google Tasks: Call Vikram"))
        self.assertEqual(len(self.posts), 1)
        # Straight away when he turned the question off.
        self.on_post(cfg={"confirm_add": False})
        self.assertFalse(guardian.confirm_add())
        self.assertTrue(guardian.add_plan("Call Vikram", confirm=False).run()
                        .startswith("Added"))
        # Never after an unsure wake; an empty title asks.
        self.on_post()
        self.assertIn("didn't add a task", guardian.add_plan("Call Vikram",
                                                             allowed=False).run())
        self.assertEqual(self.posts, [])
        self.assertIsInstance(guardian.add_plan("  ").run(), Question)

    def test_tools_route(self):
        from jarvis import tools
        self.on_post()
        t = tools.Tools.__new__(tools.Tools)
        t.screen_allowed = True
        c = t.plan("add_task", {"title": "Call Vikram", "when": "tomorrow"}).run()
        self.assertIsInstance(c, tools.Confirm)                 # confirm_add is on by default
        t.screen_allowed = False
        self.assertIn("didn't add", t.plan("add_task", {"title": "Call Vikram"}).run())
        self.assertEqual(self.posts, [])


class AddTaskAppTest(PostCase):
    def app(self, decided):
        from test_stress_helpers import FakeTools
        tools_ = FakeTools({"add_task": lambda args, ran: guardian.add_plan(
            args.get("title", ""), args.get("when", ""), confirm=guardian.confirm_add(),
            allowed=True)})
        a = make_app(self.tmp, brain=FakeBrain(decided), tools=tools_)
        a._flash = mock.Mock()
        return a

    def test_allowed_in_the_command_adds_it(self):
        self.on_post()
        a = self.app(("add_task", {"title": "Call Vikram", "when": "tomorrow"}))
        a.handle("Add a task to call Vikram tomorrow, allowed allowed.", dict(SURE_META))
        self.assertEqual(len(self.posts), 1)
        self.assertTrue(a._flash.call_args[0][0].startswith("Added to Google Tasks: Call Vikram"))

    def test_otherwise_it_asks_and_adds_nothing_yet(self):
        self.on_post()
        a = self.app(("add_task", {"title": "Call Vikram", "when": "tomorrow"}))
        a.handle("Add a task to call Vikram tomorrow.", dict(SURE_META))
        self.assertEqual(self.posts, [])
        self.assertIn("Say 'allowed, allowed'", a._pending["question"])

    def test_after_an_unsure_wake_nothing(self):
        self.on_post()
        a = self.app(("add_task", {"title": "Call Vikram", "when": "tomorrow"}))
        a.handle("Add a task to call Vikram tomorrow.", dict(UNSURE_META))
        self.assertEqual(self.posts, [])
        self.assertIsNone(a._pending)


# ---- the orchestrator, sub-agent 00 (2026-11-19) ------------------------------------------

OVERVIEW = {
    "version": 1, "generated_at": NOW.isoformat(), "day": "2026-11-19",
    "orchestrator": {"running": 1, "of": 3, "port": 8780, "status": "Watching"},
    "totals": {"pings": 19, "handled": 51}, "live_totals": {"pings": 3, "handled": 20},
    "agents": [
        {"id": "guardian", "short": "Guardian", "online": True, "status": "Overdue items",
         "today": {"pings": 11, "handled": 40}, "live_today": {"pings": 3, "handled": 20},
         "last_ping": {"ts": "2026-11-19T18:12:50+05:30", "title": "History, not live"}},
        {"id": "placement", "short": "Placement", "online": False, "status": "Paused",
         "today": {"pings": 4, "handled": 4}, "live_today": {"pings": 0, "handled": 0}},
        {"id": "academic", "short": "Academic", "online": False, "status": "Paused",
         "today": {"pings": 2}, "live_today": {"pings": 0, "handled": 0}}],
    "needs_you": [{"title": "incedo", "when": "Today 18:00–18:45", "level": "ok"},
                  {"title": "Submit form", "when": "Due today 23:59", "level": "warn"}],
    "spoken_summary": "Today your agents pinged you 3 times and handled 20 things."}


class AgentsTest(Case):
    YES = {"What did my agents do today?": {"ask": "summary"},
           "how are my agents doing": {"ask": "summary"}, "agent summary": {"ask": "summary"},
           "what did Placement do today": {"ask": "summary", "agent": "placement"},
           "Anything I need to do?": {"ask": "needs"}, "what needs me": {"ask": "needs"},
           "what's waiting on me": {"ask": "needs"},
           "Is everything running?": {"ask": "running"},
           "are my agents running": {"ask": "running"}}
    NO = ["is everything okay with you", "anything else", "what do i need to buy",
          "what did the guardian do today", "what's next"]

    def run_kind(self, args, served=OVERVIEW):
        self.on(served=served)
        return guardian.plan("agents", args).run()

    def test_phrases(self):
        for said, args in self.YES.items():
            self.assertEqual(commands.match(said, "model"), ("agents", args), said)
        for said in self.NO:
            m = commands.match(said, "model")
            self.assertFalse(m and m[0] == "agents", said)

    def test_answers_use_live_fields_only(self):
        self.assertEqual(self.run_kind({"ask": "summary"}), OVERVIEW["spoken_summary"])
        self.assertEqual(self.run_kind({"ask": "summary", "agent": "guardian"}),
                         "Guardian: 3 pings, 20 handled today. Status: Overdue items.")
        self.assertEqual(self.run_kind({"ask": "needs"}).splitlines(),
                         ["2 things need you:", "Submit form, Due today 23:59",
                          "incedo, Today 18:00–18:45"])
        self.assertEqual(self.run_kind({"ask": "running"}),
                         "1 of 3 agents running. Placement is paused. Academic is paused.")
        self.assertEqual(self.calls[-1][0], guardian.ORCH_URL)
        self.assertEqual(self.calls[-1][2], guardian.ORCH_TIMEOUT_S)

    def test_empty_and_all_on(self):
        o = dict(OVERVIEW, needs_you=[], orchestrator={"running": 3, "of": 3},
                 agents=[dict(a, online=True) for a in OVERVIEW["agents"]])
        self.assertEqual(self.run_kind({"ask": "needs"}, o), "Nothing needs you right now.")
        self.assertEqual(self.run_kind({"ask": "running"}, o),
                         "Everything is running: all 3 agents are on.")

    def test_down_reads_the_saved_copy_then_says_so(self):
        saved = self.tmp / "orch.json"
        old = dict(OVERVIEW, generated_at=(datetime.now().astimezone() -
                                           timedelta(hours=1)).isoformat())
        saved.write_text(json.dumps(old), encoding="utf-8")
        self.on(served=None)
        guardian._cfg["orchestrator_file"] = str(saved)
        text = guardian.plan("agents", {"ask": "summary"}).run()
        self.assertTrue(text.startswith(OVERVIEW["spoken_summary"]))
        self.assertIn("may be out of date", text)
        guardian._cfg["orchestrator_file"] = str(self.tmp / "none.json")
        self.assertEqual(guardian.plan("agents", {"ask": "needs"}).run(), guardian.ORCH_DOWN)
        guardian.disable()
        self.assertEqual(guardian.plan("agents", {}).run(), guardian.OFF)


if __name__ == "__main__":
    unittest.main()
