"""A PC that does not play along: shut down half way, two installs at once, a full disk, a school proxy, an antivirus, a
hand-deleted folder, an install over a stopped one (22 Dec 2026). A fake World only; keys and PINs are made up."""
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from suite import cli, manage, tasks
from suite.layout import install_lock, install_working
from suite.plan import why_it_failed
from suite.world import RealWorld

from tests.suite_fakes import FakeService, friend_files, have_crypto, make_key
from tests.test_suite_window import FAKE_KEY, Base, json_lines, run_cli

ROOT = Path(__file__).resolve().parent.parent
SUITE = ROOT / "suite"
APP = (SUITE / "SuiteApp.ps1").read_text(encoding="ascii")
PS1 = (SUITE / "Install-Suite.ps1").read_text(encoding="ascii")
LOG = (SUITE / "InstallLog.ps1").read_text(encoding="ascii")
STEP = (SUITE / "RunStep.ps1").read_text(encoding="ascii")


class CutShort(Base):
    def test_a_pc_shut_down_mid_install_goes_on_although_jarvis_started_at_sign_in(self):
        self.assertEqual(self.install("jarvis")[0], 0)
        record = self.root / "data" / "install.json"
        data = json.loads(record.read_text(encoding="utf-8"))
        self.assertTrue(data["parts"]["jarvis"]["task"])
        data["selected"] = []                               # the last thing an install writes
        record.write_text(json.dumps(data), encoding="utf-8")
        mutex = self.ctx().part("jarvis").running["value"]
        self.world.mutexes.add(mutex)                      # its sign-in task started it after the restart
        self.assertEqual(run_cli(["preflight", "--select", "jarvis"], self.world, self.root)[0], 0)
        self.assertEqual(self.install("jarvis")[0], 0)
        # shut down between making the task and writing it down
        data["parts"]["jarvis"].pop("task")
        record.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(run_cli(["preflight", "--select", "jarvis"], self.world, self.root)[0], 0)
        self.assertEqual(self.install("jarvis")[0], 0)
        self.assertEqual(len(self.world.tasks), 1)

    def test_a_folder_deleted_by_hand_leaves_a_task_that_is_still_ours(self):
        self.install("jarvis")
        (self.root / "data" / "install.json").unlink()
        self.assertTrue(self.world.tasks)
        self.assertEqual(self.install("jarvis")[0], 0)

    def test_the_same_task_of_another_folder_still_stops_it(self):
        self.install("jarvis")
        (self.root / "data" / "install.json").unlink()
        for name, xml in list(self.world.tasks.items()):
            self.world.tasks[name] = re.sub(r"<WorkingDirectory>.*?</WorkingDirectory>",
                                            lambda m: "<WorkingDirectory>D:\\Apps\\Other\\jarvis</WorkingDirectory>", xml)
        code, out = run_cli(["preflight", "--select", "jarvis"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("did not make it", out)

    def test_made_for(self):
        xml = "<WorkingDirectory>D:\\Apps\\A &amp; B\\Suite\\jarvis</WorkingDirectory>"
        self.assertTrue(tasks.made_for(xml, "d:\\apps\\a & b\\suite\\"))
        self.assertFalse(tasks.made_for(xml, "D:\\Apps\\A & B\\Sui"))
        for bad in ("", None, "<Task/>"):
            self.assertFalse(tasks.made_for(bad, "D:\\Apps"))


class TwoAtOnce(Base):
    def test_a_second_install_changes_nothing_and_says_why(self):
        data = self.root / "data"
        with install_lock(data) as got:
            self.assertTrue(got)
            self.assertTrue(install_working(data))
            code, out = self.install("jarvis")
            last = json_lines(out)[-1]
            self.assertEqual((code, last["code"], last["words"]), (1, manage.REFUSED, manage.WORKING))
            self.assertEqual(self.world.ran, [])
            self.assertIn(manage.WORKING, run_cli(["preflight", "--select", "jarvis"], self.world, self.root)[1])
            self.assertIn(manage.WORKING, run_cli(["remove", "jarvis", "--json"], self.world, self.root)[1])
            (data / manage.PENDING).write_text('{"parts": "jarvis", "options": ""}', encoding="utf-8")
            self.assertTrue(manage.dashboard(self.ctx())["pending"]["working"])
        self.assertFalse(install_working(data))
        self.assertEqual(self.install("jarvis")[0], 0)

    def test_the_lock_is_let_go_when_an_install_crashes(self):
        with mock.patch.object(manage, "_install", side_effect=RuntimeError("played")):
            with self.assertRaises(RuntimeError):
                manage.install(self.ctx(), ["jarvis"], lambda e: None)
        self.assertFalse(install_working(self.root / "data"))


class NoRoomNoNet(Base):
    def test_a_nearly_full_disk_is_said_before_anything_is_changed(self):
        self.world.free = 300
        code, out = run_cli(["preflight", "--select", "jarvis"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("300 MB is free", out)
        last = json_lines(self.install("jarvis")[1])[-1]
        self.assertEqual((last["code"], self.world.ran), (manage.REFUSED, []))
        self.world.free = 50_000
        self.assertEqual(self.install("jarvis")[0], 0)

    def test_a_disk_that_fills_up_half_way_is_a_failed_step_with_a_reason(self):
        with mock.patch("suite.plan._run_step", side_effect=OSError(28, "No space left on device")):
            code, out = self.install("jarvis")
        lines = json_lines(out)
        self.assertEqual((code, lines[-1]["code"]), (1, manage.SOME_FAILED))
        whys = [e["why"] for e in lines if e.get("state") == "failed"]
        self.assertTrue(whys and "disk is full" in " ".join(whys), whys)

    def test_pips_words_become_a_reason(self):
        for text, want in (("ProxyError('Cannot connect to proxy.', OSError('Tunnel connection failed: 407'))", "proxy"),
                           ("OSError: [WinError 225] Operation did not complete", "antivirus"),
                           ("PermissionError: [WinError 32] in use", "close"),
                           ("HINT: This error might have occurred since this system does not have Windows Long Path "
                            "support enabled.", "too long"),
                           ("ERROR: No matching distribution found for onnxruntime", "not found")):
            self.assertIn(want, why_it_failed(text).lower(), text)

    def test_a_program_windows_will_not_start_is_an_answer_not_a_crash(self):
        with mock.patch("subprocess.run", side_effect=OSError(13, "blocked")):
            ran = RealWorld().run(["py", "-3.12"])
        self.assertNotEqual(ran.code, 0)
        self.assertIn("could not be started", ran.out)

    def test_a_damaged_record_is_named_and_is_not_called_a_trial(self):
        self.install("jarvis")
        record = self.root / "data" / "install.json"
        record.write_bytes(b"\0" * 40)                     # what a power cut leaves
        for args in (["preflight", "--select", "jarvis"], ["install", "--progress-json", "--parts", "jarvis"]):
            out = run_cli(args, self.world, self.root)[1]
            self.assertIn("install.json", out)
            self.assertIn("start the Nova installer again", out)
            self.assertNotIn("trial", out.lower())
        record.unlink()                                    # the one next thing to do works
        self.assertEqual(self.install("jarvis")[0], 0)


class OddInput(Base):
    def test_a_mark_before_the_first_word_is_not_part_of_the_key(self):
        payload = json.dumps({"keys": {"ANTHROPIC_API_KEY": FAKE_KEY}, "inputs": {}})
        for mark in ("\ufeff", "\u00ef\u00bb\u00bf"):
            io_ = cli._Io(mock.Mock(encoding="cp1252", readline=lambda m=mark: m + payload + "\n"))
            self.assertEqual(json.loads(io_.line())["keys"]["ANTHROPIC_API_KEY"], FAKE_KEY)
        io_ = cli._Io(mock.Mock(encoding="utf-8", readline=lambda: "\u00e9t\u00e9\n"))
        self.assertEqual(io_.line(), "\u00e9t\u00e9\n")

    def test_save_keys_never_answers_with_an_empty_name(self):
        out = run_cli(["save-keys", "--json"], self.world, self.root, stdin="[]\n")[1]
        got = json_lines(out)[-1]
        self.assertFalse(got["ok"])
        self.assertNotIn("", got["problems"])


class StartThemNow(Base):
    def test_what_was_installed_is_started_and_a_missing_one_is_said(self):
        self.install("jarvis,hub")
        ctx = self.ctx()
        jarvis = ctx.part("jarvis")

        def on_spawn(world, argv):
            if "jarvis" in " ".join(argv):
                world.mutexes.add(jarvis.running["value"])
        self.world.on_spawn = on_spawn
        self.world.env["ANTHROPIC_API_KEY"] = FAKE_KEY
        code, out = run_cli(["start-apps", "--parts", "jarvis,hub", "--json"], self.world, self.root)
        got = json_lines(out)[-1]
        rows = {r["id"]: r for r in got["rows"]}
        self.assertTrue(rows["jarvis"]["ok"], rows)
        self.assertFalse(rows["hub"]["ok"])
        self.assertEqual((code, got["ok"]), (1, False))
        self.assertIn("Jarvis is running.", got["words"])
        self.assertIn(rows["hub"]["words"], got["words"])
        # again: Jarvis runs already, so it is not started a second time
        before = len([s for s in self.world.spawned if "jarvis" in " ".join(s["argv"])])
        run_cli(["start-apps", "--parts", "jarvis", "--json"], self.world, self.root)
        self.assertEqual(len([s for s in self.world.spawned if "jarvis" in " ".join(s["argv"])]), before)

    def test_nothing_installed(self):
        got = json_lines(run_cli(["start-apps", "--parts", "jarvis", "--json"], self.world, self.root)[1])[-1]
        self.assertEqual((got["ok"], got["rows"]), (False, []))

    def test_every_row_has_its_picture_from_the_first_event(self):
        plan = json_lines(self.install("jarvis,hub")[1])[0]
        self.assertEqual(plan["event"], "plan")
        for p in plan["parts"]:
            self.assertTrue(Path(p["icon"]).is_file(), p)


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class OverAStoppedInstall(Base):
    """The friend's PC: activated, keys saved, the install stopped. A newer pack is run over it."""

    def test_keys_are_kept_and_the_pin_is_not_asked_again(self):
        key, public, _ = make_key()
        friend_files(self.root / "suite", public)
        service = FakeService(self.world, key)
        self.assertEqual(run_cli(["activate", "--json"], self.world, self.root, stdin="ABCD-2345\n")[0], 0)
        self.world.env["ANTHROPIC_API_KEY"] = FAKE_KEY
        (self.root / "data" / manage.PENDING).write_text('{"parts": "jarvis", "options": ""}', encoding="utf-8")

        pack = self.root / "newer-pack"                    # its own folder: no data, the same friend files
        import shutil
        for name in ("jarvis", "hub", "suite"):
            if (self.root / name).is_dir():
                shutil.copytree(self.root / name, pack / name)
        friend_files(pack / "suite", public)

        def asked(days):
            self.world.clock += days * 86400
            out = run_cli(["needs", "--parts", "jarvis", "--into", str(self.root), "--json"], self.world, pack)[1]
            return json_lines(out)[-1]
        for days in (0, 10):                               # also when it was not opened for days: the service is asked
            got = asked(days)
            self.assertFalse(got["pin"]["needed"], got["pin"])
            row = [r for r in got["keys"] if r["env"] == "ANTHROPIC_API_KEY"][0]
            self.assertTrue(row["saved"])
            self.assertNotIn(FAKE_KEY, json.dumps(got))
        # its box left empty: the saved key stays, and the install goes on without a PIN
        run_cli(["save-keys", "--json"], self.world, self.root, stdin='{"keys": {"ANTHROPIC_API_KEY": ""}, "inputs": {}}\n')
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], FAKE_KEY)
        self.assertEqual(self.install("jarvis")[0], 0)
        self.assertEqual(sum(r["url"].endswith("/activate") for r in self.world.requests), 1)
        # an invite that was switched off is still refused
        service.state = "revoked"
        self.world.clock += 10 * 86400
        self.assertTrue(asked(0)["pin"]["needed"])

    def test_the_window_asks_about_the_install_folder(self):
        block = APP[APP.index("function Open-Keys"):]
        self.assertIn('"--into"', block[:block.index("\n}")])


class ScriptText(unittest.TestCase):
    """What only Windows can run, by its text."""

    def test_no_script_hides_a_native_programs_words_by_hand(self):
        found = []
        for folder in (SUITE, ROOT / "suite-pack"):
            for f in folder.glob("*.ps1") if folder.is_dir() else ():
                for n, line in enumerate(f.read_text(encoding="ascii").splitlines(), 1):
                    if not line.strip().startswith("#") and re.search(r"2>\s*(\$null|&1)", line):
                        found.append(f"{f.name}:{n}: {line.strip()}")
        self.assertEqual(found, [])
        finder = PS1[PS1.index("function Find-Python"):PS1.index("function Get-Python")]
        self.assertIn("Run-Program", finder)
        self.assertNotRegex(finder, r"&\s+\$exe")

    def test_the_helper_keeps_every_argument_and_never_throws(self):
        body = LOG[LOG.index("function Run-Program"):LOG.index("function Last-Line")]
        for piece in ("Win-Arg $_", "RedirectStandardError = $true", "ReadToEndAsync()", "catch { return @{ code = -1"):
            self.assertIn(piece, body)

    def test_nothing_ends_in_silence(self):
        for text in (PS1, APP):
            self.assertRegex(text, r"(?m)^trap \{")
        self.assertIn('"NOVA-34" { return @{ title = ', LOG)
        start = (SUITE / "Install-Nova.cmd").read_text(encoding="ascii")
        self.assertLess(start.index('-Probe || set "BLOCKED=1"'), start.index('-WindowStyle Hidden -File'))
        self.assertIn("NOVA-19", STEP[STEP.rindex("ConvertTo-Json"):])

    def test_the_pictures_do_not_open_the_first_page_themselves(self):
        block = APP[APP.index("$window.Add_ContentRendered({"):]
        self.assertLess(block.index("if ($Pictures) { return }"), block.index("$timer.Start()"))

    def test_start_them_now(self):
        self.assertIn('x:Name="StartBox"', APP)
        self.assertIn('Start-Call "root" @("start-apps", "--parts", ($script:startIds -join ","), "--json")', APP)
        self.assertIn("$uiDoneBtn.Add_Click({ Guarded { Leave-Install } })", APP)


if __name__ == "__main__":
    unittest.main()
