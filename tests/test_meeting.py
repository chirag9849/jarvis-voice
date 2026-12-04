""""Join my next meeting" (owner item 9, join only, 2026-11-20).

Fakes only: a fake requests.get for the Guardian (no network, not even localhost), temp
files, fixed clocks, a fake page opener (Brave is never touched, nothing is clicked).
"""
import logging
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jarvis import guardian, meeting as M

logging.getLogger("jarvis.guardian").setLevel(logging.CRITICAL)

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 20, 16, 0, tzinfo=IST)
MEET = "https://meet.google.com/abc-defg-hij"
ZOOM = "https://us02web.zoom.us/j/81234567890?pwd=XyZ"
TEAMS = ("https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0"
         "?context=%7b%22Tid%22%3a%221%22%7d")


def ev(title, start, end, **extra):
    return dict({"kind": "meeting", "title": title, "start": start.isoformat(),
                 "end": end.isoformat(), "done": False}, **extra)


def state(events, next_meeting=None):
    s = {"generated_at": NOW.isoformat(), "tasks": [], "agent": {}, "kpis": {},
         "day": {"events": events}}
    if next_meeting:
        s["next_meeting"] = next_meeting
    return s


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = state([])
        self.down = False

        def get(url, params=None, timeout=None):
            if self.down:
                raise ConnectionError("down")
            return Resp(self.state)
        guardian.enable({"state_file": str(self.tmp / "none.json")}, get=get)
        M.enable()
        self.opened = []
        p = mock.patch.object(M, "_open", lambda url: self.opened.append(url) or "opened")
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        M.disable()
        guardian.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestWords(unittest.TestCase):
    def test_requests(self):
        for said in ["join my next meeting", "Hey Jarvis, join the meeting", "join my meeting",
                     "open my next meeting link", "open the meeting link",
                     "join my next zoom meeting", "join the teams call", "join my next one",
                     "take me to my next meeting", "meeting join karo"]:
            with self.subTest(said=said):
                self.assertEqual(M.match(said), ("join_meeting", {}))

    def test_times(self):
        self.assertEqual(M.match("join my 3 o'clock"), ("join_meeting", {"at": "3:00"}))
        self.assertEqual(M.match("join my 3 pm meeting"),
                         ("join_meeting", {"at": "3:00", "ampm": "pm"}))
        self.assertEqual(M.match("join the 5:30 meeting"), ("join_meeting", {"at": "5:30"}))
        self.assertEqual(M.match("join my 11 am call"),
                         ("join_meeting", {"at": "11:00", "ampm": "am"}))

    def test_not_requests(self):
        for said in ["I have to join the meeting at 5", "he said join the meeting later",
                     "join the club", "the meeting was long", "join my 99 o'clock",
                     "remind me to join the meeting", ""]:
            with self.subTest(said=said):
                self.assertIsNone(M.match(said))

    def test_commands_say_lines_really_match(self):
        for said in M.COMMANDS[0]["say"]:
            with self.subTest(said=said):
                self.assertIsNotNone(M.match(said))


class TestLinks(unittest.TestCase):
    def test_shapes(self):
        start, end = NOW, NOW + timedelta(hours=1)
        cases = [
            ({"join_url": MEET}, MEET),
            ({"hangoutLink": MEET}, MEET),
            ({"conferenceData": {"entryPoints": [
                {"entryPointType": "phone", "uri": "tel:+1-555"},
                {"entryPointType": "video", "uri": MEET}]}}, MEET),
            ({"onlineMeeting": {"joinUrl": TEAMS}}, TEAMS),
            ({"location": "Zoom: " + ZOOM + "."}, ZOOM),
            ({"location": {"displayName": "Microsoft Teams Meeting"},
              "bodyPreview": "Join here: " + TEAMS + " Meeting ID: 1"}, TEAMS),
            ({"description": "<p>Join with Google Meet: <a href=\"" + MEET + "\">" + MEET +
                             "</a></p>"}, MEET),
            ({"body": {"content": "Click " + ZOOM + ", thanks"}}, ZOOM),
        ]
        for extra, want in cases:
            with self.subTest(extra=extra):
                self.assertEqual(M.join_link(ev("x", start, end, **extra)), want)

    def test_rejects_other_hosts_and_http(self):
        for bad in ["http://meet.google.com/abc-defg-hij",
                    "https://meet.google.com.evil.com/abc-defg-hij",
                    "https://evilzoom.us/j/123", "https://zoom.us.evil.com/j/1",
                    "https://example.com/?u=https://meet.google.com/abc-defg-hij",
                    "https://user@meet.google.com/abc-defg-hij",
                    "https://teams.microsoft.com/settings",
                    "https://calendar.google.com/calendar/event?eid=abc"]:
            with self.subTest(bad=bad):
                self.assertFalse(M.link_ok(bad))
        self.assertIsNone(M.join_link({"description": "notes at https://docs.google.com/x"}))
        self.assertTrue(M.link_ok("https://zoom.us/j/81234567890"))
        self.assertTrue(M.link_ok("https://teams.live.com/meet/9876543210"))


class TestJoin(Base):
    def test_opens_next_meeting_link_and_stops(self):
        self.state = state([ev("Finance club", NOW + timedelta(minutes=20),
                               NOW + timedelta(minutes=50), hangoutLink=MEET)])
        out = M.join(now=NOW)
        self.assertEqual(self.opened, [MEET])
        self.assertEqual(out, "Opened the Meet link for Finance club (at 4:20 pm). "
                              "Click Join when you're ready.")

    def test_next_meeting_field_wins(self):
        self.state = state([ev("Finance club", NOW + timedelta(minutes=20),
                               NOW + timedelta(minutes=50))],
                           next_meeting={"title": "Finance club",
                                         "start": (NOW + timedelta(minutes=20)).isoformat(),
                                         "end": (NOW + timedelta(minutes=50)).isoformat(),
                                         "join_url": ZOOM})
        M.join(now=NOW)
        self.assertEqual(self.opened, [ZOOM])

    def test_meeting_under_way(self):
        self.state = state([ev("Standup", NOW - timedelta(minutes=10),
                               NOW + timedelta(minutes=20), location=TEAMS)])
        out = M.join(now=NOW)
        self.assertEqual(self.opened, [TEAMS])
        self.assertIn("started at 3:50 pm", out)

    def test_no_link_yet(self):
        self.state = state([ev("Finance club", NOW + timedelta(minutes=20),
                               NOW + timedelta(minutes=50))])
        out = M.join(now=NOW)
        self.assertEqual(self.opened, [])
        self.assertTrue(out.endswith(M.NO_LINK))
        self.assertIn("Finance club", out)

    def test_nothing_in_the_next_hour(self):
        self.state = state([ev("Done one", NOW - timedelta(hours=2), NOW - timedelta(hours=1),
                               hangoutLink=MEET),
                            ev("Case prep", NOW + timedelta(minutes=90),
                               NOW + timedelta(minutes=120), hangoutLink=MEET)])
        out = M.join(now=NOW)
        self.assertEqual(out, "No meeting in the next hour. Your next one is Case prep at 5:30 pm.")
        self.assertEqual(self.opened, [])

    def test_nothing_today(self):
        self.assertEqual(M.join(now=NOW), "No meeting in the next hour, and none later today.")

    def test_blocks_are_not_meetings(self):
        self.state = state([{"kind": "block", "title": "incedo",
                             "start": (NOW + timedelta(minutes=5)).isoformat(),
                             "end": (NOW + timedelta(minutes=50)).isoformat()}])
        self.assertIn("No meeting", M.join(now=NOW))

    def test_by_time(self):
        self.state = state([ev("Early", NOW + timedelta(minutes=10), NOW + timedelta(minutes=40),
                               hangoutLink=MEET),
                            ev("Late", NOW.replace(hour=17, minute=30),
                               NOW.replace(hour=18), location=ZOOM)])
        M.join(at="5:30", now=NOW)
        self.assertEqual(self.opened, [ZOOM])
        out = M.join(at="9:00", now=NOW)
        self.assertIn("I don't see a meeting at 9:00 today", out)
        self.assertIn("Late at 5:30 pm", out)

    def test_guardian_down_and_off(self):
        self.down = True
        self.assertEqual(M.join(now=NOW), M.NO_GUARDIAN)
        guardian.disable()
        self.assertEqual(M.join(now=NOW), M.OFF)
        self.assertEqual(self.opened, [])

    def test_plan_contract(self):
        self.assertIsNone(M.plan("brief", {}))
        self.assertIn("join the next one", M.plan("join_meeting", {}).label)
        from jarvis.tools import ToolError
        with self.assertRaises(ToolError):
            M.plan("join_meeting", {"at": "soon"})

    def test_plan_run_uses_now(self):
        self.state = state([ev("Finance club", datetime.now(IST) + timedelta(minutes=20),
                               datetime.now(IST) + timedelta(minutes=50), hangoutLink=MEET)])
        out = M.plan("join_meeting", {}).run()
        self.assertEqual(self.opened, [MEET])
        self.assertIn("Click Join", out)


if __name__ == "__main__":
    unittest.main()
