"""The "a new version is here" notification: when it shows, how often, and what its buttons do. No network, no real
notification: a fake World records what would be shown."""
import contextlib
import io
import json
import threading
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from suite import manage, notice, plan
from suite.context import make_ctx
from suite.layout import install_lock
from suite.world import HttpReply

from tests.suite_fakes import FakeWorld, temp_root, write_part
from tests import test_suite_friend as friend_tests

SUITE = Path(__file__).resolve().parent.parent / "suite"


def buttons(xml):
    return [(a.get("content"), a.get("activationType"), a.get("arguments")) for a in ET.fromstring(xml).iter("action")]


def texts(xml):
    return [t.text for t in ET.fromstring(xml).iter("text")]


class FriendNoticeTests(friend_tests.FriendBase):
    installed = friend_tests.CheckTests.installed
    cli = friend_tests.CheckTests.cli

    def setUp(self):
        super().setUp()
        self.activate()
        self.version("20260101.000000", "1.4")
        self.offer("20270101.000000", "1.5")
        self.installed()

    def version(self, version, label):
        (self.root / "pack_version.json").write_text(json.dumps({"version": version, "label": label}), encoding="utf-8")

    def offer(self, version, label):
        self.service.pack = {"version": version, "label": label}

    def run_notice(self):
        notice.run(self.ctx)
        return self.world.notices

    def spawned_notices(self):
        return [s for s in self.world.spawned if s["argv"][-1] == "notice"]

    def test_newer_is_announced_in_plain_words(self):
        [shown] = self.run_notice()
        self.assertEqual(texts(shown["xml"]), ["Nova 1.5 is ready", "Your settings, keys and data are kept."])
        self.assertEqual(buttons(shown["xml"]), [("Update now", "protocol", "nova-update:"),
                                                 ("Later", "system", "dismiss")])
        self.assertTrue(Path(shown["icon"]).read_bytes().startswith(b"\x89PNG"))

    def test_the_click_opens_the_window_and_starts_its_update(self):
        [shown] = self.run_notice()
        self.assertEqual(shown["command"], "powershell.exe " + manage.window_arguments(self.ctx, "-Update"))
        window = (SUITE / "SuiteApp.ps1").read_text(encoding="ascii")
        self.assertIn("[switch]$Update", window)
        self.assertIn('if ($Update) { Run-InConsole "update" }', window)        # what the Update button runs
        self.assertIn('$updateBtn.Add_Click({ Run-InConsole "update" })', window)

    def test_same_and_older_are_not_announced(self):
        for version in ("20260101.000000", "20250101.000000"):
            self.offer(version, "1.4")
            self.assertEqual(self.run_notice(), [], version)

    def test_damaged_version_text_shows_nothing(self):
        for bad in ("", "1.5", "20270101.000000; calc", None, 7):
            self.offer(bad, "1.5")
            self.assertEqual(self.run_notice(), [], repr(bad))
        self.offer("20270101.000000", "1.5")
        (self.root / "pack_version.json").write_text("{half", encoding="utf-8")
        self.assertEqual(self.run_notice(), [])

    def test_once_a_day_for_each_version(self):
        self.assertEqual(len(self.run_notice()), 1)
        self.assertEqual(len(self.run_notice()), 1)               # "Later", or no answer, then another start today
        self.world.clock += 86400
        self.assertEqual(len(self.run_notice()), 2)
        self.offer("20270201.000000", "1.6")
        self.assertEqual(len(self.run_notice()), 3)
        self.assertEqual(len(list(self.ctx.layout.data.glob("notice-*.shown"))), 2)    # yesterday's is tidied away

    def test_apps_starting_together_show_one(self):
        threads = [threading.Thread(target=notice.run, args=(self.ctx,)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.world.notices), 1)

    def test_a_notification_windows_refused_is_tried_at_the_next_start(self):
        self.world.notify_ok = False
        self.run_notice()
        self.world.notify_ok = True
        self.assertEqual(len(self.run_notice()), 2)

    def test_offline_shows_nothing(self):
        self.world.http_handler = FakeWorld().http_handler
        self.assertEqual(self.run_notice(), [])

    def test_network_not_up_at_sign_in_is_asked_once_more(self):
        answer, calls = self.world.http_handler, []

        def late(*a):
            calls.append(1)
            return answer(*a) if len(calls) > 1 else FakeWorld().http_handler(*a)
        self.world.http_handler = late
        self.assertEqual(len(self.run_notice()), 1)

    def test_cancelled_shows_nothing(self):
        self.service.state = "cancelled"
        self.assertEqual(self.run_notice(), [])
        self.assertEqual(self.access.status(), "cancelled")

    def test_a_lapsed_pc_is_left_to_the_hourly_check(self):
        self.world.clock += 4 * 86400
        before = len(self.world.requests)
        self.assertEqual(self.run_notice(), [])
        self.assertEqual(len(self.world.requests), before)

    def test_trial_shows_nothing_and_starts_nothing(self):
        self.ctx.state.set_flag("trial", True)
        self.assertEqual(self.run_notice(), [])
        notice.later(self.ctx)
        self.assertEqual(self.world.spawned, [])

    def test_quiet_while_an_install_works(self):
        with install_lock(self.ctx.layout.data) as free:
            self.assertTrue(free)
            self.assertEqual(self.run_notice(), [])

    def test_mac_has_nothing_to_carry_it(self):
        self.world._platform = "mac"
        notice.later(self.ctx)
        self.assertEqual((self.run_notice(), self.world.spawned), ([], []))

    def test_starting_an_app_looks_on_the_side(self):
        for command in ("start", "open"):
            self.world.spawned.clear()
            code, out = self.cli(command, "jarvis")
            self.assertEqual(code, 0, out)
            [side] = self.spawned_notices()
            self.assertEqual(side["argv"], plan.suite_argv(self.world.python_exe(), self.ctx.layout, "notice"))
            self.assertEqual(side["cwd"], str(self.ctx.layout.root))
            self.world.mutexes.clear()
        self.assertEqual(self.world.notices, [])                  # nothing was asked or shown inside the start itself
        self.assertEqual(self.cli("notice")[0], 0)
        self.assertEqual(len(self.world.notices), 1)

    def test_a_side_look_that_cannot_start_never_breaks_the_start(self):
        def refuse(world, argv):
            if argv[-1] == "notice":
                raise OSError("no")
            world.mutexes.add("Local\\J")
        self.world.on_spawn = refuse
        code, out = self.cli("start", "jarvis")
        self.assertEqual((code, out.strip()), (0, "Jarvis is running."))

    def test_removing_nova_takes_the_registration_away(self):
        with contextlib.redirect_stdout(io.StringIO()):
            manage.remove_all(self.ctx, lambda *_: None)
        self.assertEqual(self.world.notices_forgotten, 1)


class OpenNoticeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis", source={"github": "someone/jarvis-voice"}, version="v1.0")
        self.world = FakeWorld()
        self.release("v1.2")
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.ctx.state.record_install("windows", ["jarvis"], "py", self.world.now())

    def tearDown(self):
        self.tmp.cleanup()

    def release(self, tag):
        self.world.http_handler = lambda *a: HttpReply(200, json.dumps(
            {"tag_name": tag, "zipball_url": "https://example.test/zip"}).encode())

    def test_a_newer_release_is_announced_once(self):
        notice.run(self.ctx)
        notice.run(self.ctx)
        [shown] = self.world.notices
        self.assertEqual(texts(shown["xml"])[0], "Jarvis v1.2 is ready")

    def test_same_older_and_offline_show_nothing(self):
        for tag in ("v1.0", "v0.9", ""):
            self.release(tag)
            notice.run(self.ctx)
        self.world.http_handler = FakeWorld().http_handler
        notice.run(self.ctx)
        self.assertEqual(self.world.notices, [])

    def test_no_repository_means_no_look(self):
        write_part(self.root, "jarvis")
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        notice.later(ctx)
        self.assertEqual((self.world.spawned, self.world.requests), ([], []))

    def test_sign_in_goes_through_nova_only_for_a_part_with_a_repository(self):
        write_part(self.root, "jarvis", source={"github": "someone/jarvis-voice"}, at_sign_in=True)
        write_part(self.root, "plain", at_sign_in=True)
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        made = plan.build_plan(ctx.parts, ctx.layout, "windows", ["jarvis", "plain"], user="pc\\me")
        argv = {s.part: s.argv for s in made.steps if s.kind == "task"}
        self.assertEqual(argv["jarvis"][-2:], ["start", "jarvis"])
        self.assertNotIn("suite", argv["plain"])


class ToastXmlTests(unittest.TestCase):
    def test_words_from_outside_cannot_break_the_xml(self):
        xml = notice.toast_xml('Nova <1.5> & "more" is ready', Path(__file__).resolve())
        self.assertEqual(texts(xml)[0], 'Nova <1.5> & "more" is ready')
        self.assertEqual(len(buttons(xml)), 2)


if __name__ == "__main__":
    unittest.main()
