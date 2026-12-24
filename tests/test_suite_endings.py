"""Every install says how it ended (22 Dec 2026: on a friend's PC the window said "The install stopped without an
answer." and nothing else). The cause was an empty "--options": Windows PowerShell 5.1 drops an empty argument, so the
command could not be read, and Python's words went to a hidden window. The .ps1 files cannot run here; what Python does
is tested for real, the scripts by their text. suite-pack/Play-Endings.ps1 plays the ends on a Windows PC."""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from suite import cli, manage, status
from suite.world import Ran

from tests.test_suite_window import DESKTOP, FAKE_KEY, PROGRAMS, Base, json_lines, run_cli

ROOT = Path(__file__).resolve().parent.parent
SUITE = ROOT / "suite"
APP = (SUITE / "SuiteApp.ps1").read_text(encoding="ascii")
STEP = (SUITE / "RunStep.ps1").read_text(encoding="ascii")
LOG = (SUITE / "InstallLog.ps1").read_text(encoding="ascii")


class AnswerEndTests(Base):
    def answer(self, args):
        path = self.root / "answer.jsonl"
        path.write_text('{"event":"start"}\n', encoding="utf-8")       # RunStep.ps1's own first line stays
        code, out = run_cli(["--answer-file", str(path)] + args, self.world, self.root)
        self.assertEqual(out, "")
        lines = json_lines(path.read_text(encoding="utf-8"))
        self.assertEqual(lines[0], {"event": "start"})
        return code, lines[-1]

    def test_the_friends_command_line_installs(self):
        # the exact arguments that arrived: "--options" with its empty value dropped
        code, last = self.answer(["install", "--progress-json", "--parts", "jarvis", "--options", "--desktop", DESKTOP,
                                  "--programs", PROGRAMS])
        self.assertEqual((code, last["event"], last["ok"], last["code"]), (0, "done", True, ""))

    def test_the_last_line_can_be_read_by_windows_powershell(self):
        # 24 Dec 2026: the shared steps stood under an empty name, so ConvertFrom-Json refused the line that said "done"
        # and every friend's install ended with "The install stopped" (json_lines reads as strictly as Windows does)
        said = json_lines(status.as_json({"event": "done", "results": {"": "ok", "jarvis": "ok"}, "rows": [{"": 1}]}))
        self.assertEqual(said, [{"event": "done", "results": {"suite": "ok", "jarvis": "ok"}, "rows": [{"suite": 1}]}])

    def test_the_windows_own_form_installs(self):
        for given in ("--options=", "--options"):
            args = cli._parser().parse_args(["install", "--parts", "jarvis", given, "--desktop", "D"])
            self.assertEqual((args.options, args.desktop), ("", "D"))

    def test_a_command_that_cannot_be_read_says_so(self):
        with mock.patch("sys.stderr"):
            code, last = self.answer(["install", "--no-such-thing"])
        self.assertEqual((code, last["event"], last["code"]), (2, "done", manage.BAD_COMMAND))
        self.assertIn("--no-such-thing", last["words"])

    def test_a_bad_account_and_a_damaged_copy_end_with_a_done_line(self):
        code, last = self.answer(["install", "--progress-json", "--parts", "jarvis"])
        self.assertEqual(code, 0)
        path = self.root / "b.jsonl"
        out = cli.main(["--root", str(self.root), "--user", "PC\\Ann", "--answer-file", str(path), "install", "--parts",
                        "jarvis"], suite_dir=self.root / "suite")
        last = json_lines(path.read_text(encoding="utf-8"))[-1]
        self.assertEqual((out, last["event"], last["code"]), (2, "done", manage.DAMAGED))
        self.assertIn("--sid", last["words"])
        (self.root / "suite" / "invite.json").write_text("{}", encoding="utf-8")
        code, last = self.answer(["install", "--progress-json", "--parts", "jarvis"])
        self.assertEqual((code, last["event"], last["code"]), (2, "done", manage.DAMAGED))
        self.assertIn("activation_public.json", last["words"])

    def test_a_part_that_is_not_there_ends_with_a_done_line(self):
        code, last = self.answer(["install", "--progress-json", "--parts", "nope"])
        self.assertEqual((code, last["event"], last["ok"], last["code"]), (1, "done", False, manage.REFUSED))

    def test_other_commands_keep_their_own_last_line(self):
        self.install("jarvis")
        code, last = self.answer(["remove", "jarvis", "--json"])
        self.assertEqual(code, 0)
        self.assertNotIn("event", last)

    def test_the_real_python_writes_the_end_line(self):
        path = self.root / "real.jsonl"
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        done = subprocess.run([sys.executable, "-u", "-E", "-s", "-m", "suite", "--root", str(self.root),
                               "--answer-file", str(path), "install", "--bad"], cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=60, check=False)
        self.assertEqual(done.returncode, 2)
        self.assertIn("--bad", done.stderr)             # RunStep.ps1 puts this in the log
        self.assertEqual(json_lines(path.read_text(encoding="utf-8"))[-1]["code"], manage.BAD_COMMAND)


class GoOnTests(Base):
    def waiting(self, parts, options=""):
        path = self.root / "data" / manage.PENDING
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"parts": parts, "options": options}), encoding="utf-8")
        return path

    def test_a_stopped_install_shows_its_apps_with_their_real_state(self):
        self.waiting("jarvis,hub", "jarvis.x")
        layout = self.ctx().layout
        self.make_venv(["py", "-m", "venv", str(layout.venv("hub"))], None, None)
        d = manage.dashboard(self.ctx())
        self.assertEqual(d["pending"], {"parts": ["jarvis", "hub"], "options": ["jarvis.x"], "titles": ["Jarvis", "Hub"],
                                        "working": False})
        cards = {c["id"]: c for c in d["cards"]}
        self.assertEqual([cards[i]["status"] for i in ("jarvis", "hub", "watch")],
                         ["Not finished", "Not finished", "Not installed"])
        self.assertIn("nothing of it is set up", cards["jarvis"]["why"])
        self.assertIn("the parts it runs on are still to be downloaded", cards["hub"]["why"])
        self.assertFalse(cards["watch"]["pending"])

    def test_going_on_does_only_what_is_left_and_then_nothing_waits(self):
        path = self.waiting("jarvis,hub")

        def no_hub(argv, cwd, inp):
            if argv[1:3] == ["-m", "venv"] and argv[3].endswith("hub"):
                return Ran(1, "no")
            return self.make_venv(argv, cwd, inp)
        self.world.run_hook = no_hub
        code, out = self.install("jarvis,hub")
        self.assertEqual((code, json_lines(out)[-1]["code"]), (1, manage.SOME_FAILED))
        self.assertEqual(manage.pending(self.ctx())["parts"], ["hub"])
        self.world.run_hook = self.make_venv
        self.world.ran.clear()
        code, _ = self.install("jarvis,hub")
        self.assertEqual(code, 0)
        made = [r["argv"][3] for r in self.world.ran if r["argv"][1:3] == ["-m", "venv"]]
        self.assertEqual([Path(m).name for m in made], ["hub"])         # Jarvis's own was there already
        self.assertFalse(path.exists())

    def test_a_removed_app_no_longer_waits(self):
        self.install("jarvis")
        self.waiting("jarvis,hub")
        run_cli(["remove", "jarvis", "--json"], self.world, self.root)
        self.assertEqual(manage.pending(self.ctx())["parts"], ["hub"])

    def test_a_damaged_file_is_no_waiting_install(self):
        path = self.waiting("jarvis")
        for text in ("", "[]", '{"parts": 4}', '{"parts": "nope"}'):
            path.write_text(text, encoding="utf-8")
            self.assertEqual(manage.pending(self.ctx()), {"parts": [], "options": []})


class WayBackTests(Base):
    """The Nova icon is there before the long downloads, so a closed window or a cut-short install has a way back."""

    def test_the_icon_is_made_before_the_first_long_step(self):
        seen = []

        def look(argv, cwd, inp):
            seen.append(sorted(Path(p.replace("\\", "/")).name for p in self.world.shortcuts))
            return self.make_venv(argv, cwd, inp)
        self.world.run_hook = look
        self.assertEqual(self.install("jarvis")[0], 0)
        self.assertEqual(seen[0], ["Nova.lnk", "Nova.lnk"])           # the Desktop and the Start menu
        self.assertIn("Jarvis.lnk", [Path(p.replace("\\", "/")).name for p in self.world.shortcuts])

    def test_an_icon_windows_refuses_does_not_stop_the_install(self):
        with mock.patch.object(manage, "shortcuts", side_effect=[OSError("no"), {"why": ""}]):
            code, out = self.install("jarvis")
        self.assertEqual((code, json_lines(out)[-1]["ok"]), (0, True))


def pwsh() -> str:
    """PowerShell, when this PC has one: Windows' own, or PowerShell 7 (NOVA_PWSH, or on the PATH)."""
    return os.environ.get("NOVA_PWSH") or shutil.which("powershell") or shutil.which("pwsh") or ""


class WindowFaultTests(unittest.TestCase):
    """What can go wrong in the window itself (24 Dec 2026). By text here; played for real where there is a PowerShell."""

    def test_played_with_the_windows_own_functions(self):
        play = ROOT / "suite-pack" / "Play-Faults.ps1"
        if not (play.is_file() and pwsh()):
            self.skipTest("no PowerShell on this PC (set NOVA_PWSH), or the public copy")
        done = subprocess.run([pwsh(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(play), "-Python", sys.executable],
                              capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_line_that_cannot_be_shown_never_takes_the_end_with_it(self):
        self.assertEqual(APP.count("& $a.onLine"), 1)                  # only inside Give-Line's try
        self.assertRegex(APP, r"try \{ & \$a\.onLine \$line \$a\.tag \}\s*catch \{ Write-Log")

    def test_a_quick_step_has_a_limit_and_a_mistake_gives_the_buttons_back(self):
        self.assertIn("$script:quickLimit = 300", APP)
        self.assertIn("function Window-Fault", APP)
        self.assertNotIn("Something went wrong in the window", APP)    # the old dead end: words, and every button off
        for caller in ("& $c.done (Said-By $c.out) $code $c.tag } catch { Window-Fault $_ $true }",
                       "& $a.done $code $a.last $a.tag } catch { Window-Fault $_ $true }", "& $block } catch { Window-Fault $_ }"):
            self.assertIn(caller, APP)

    def test_every_stop_before_the_install_page_offers_the_log(self):
        for code in ("30", "31", "32", "33", "36"):
            self.assertIn(f'Say-Stop "NOVA-{code}"', APP)
        body = APP[APP.index("function Say-Stop"):APP.index("function Show-Page")]
        self.assertIn('$uiStopTools.Visibility = "Visible"', body)
        self.assertIn("Hide-Private $words", body)
        for wire in ("$uiCopyBtn.Add_Click({ Guarded { Copy-Details } })", "$uiLogBtn.Add_Click({ Guarded { Open-Log } })"):
            self.assertIn(wire, APP)

    def test_a_dashboard_that_cannot_be_read_still_goes_on_with_the_install(self):
        body = APP[APP.index("could not read its own status"):]
        body = body[:body.index("return")]
        self.assertIn("Waiting-Install", body)
        self.assertIn("Show-GoOn", body)

    def test_every_code_says_what_to_do(self):
        for code, rest in re.findall(r'"(NOVA-\d\d)" \{ return @\{(.*?)\} \}', LOG, re.S):
            self.assertRegex(rest, r'what = \(?"[^"]', code)
            self.assertRegex(rest, r'next = "[^"]', code)

    def test_a_box_names_the_log_without_the_accounts_name(self):
        for text in (APP, (SUITE / "Install-Suite.ps1").read_text(encoding="ascii")):
            for m in re.finditer(r"Tell-Person ", text):
                self.assertNotIn("Log-Path", text[m.start():text.index("\n", m.start())])
        self.assertIn('$script:LogPlace = "%TEMP%\\Nova\\install-log.txt"', LOG)


class ScriptTests(unittest.TestCase):
    def test_no_argument_of_an_install_can_be_empty(self):
        self.assertEqual(APP.count('("--options=" + '), 2)
        self.assertNotIn('"--options",', APP)
        self.assertIn('"arg=" + $one', APP)
        self.assertNotIn("& (Quote", STEP)

    def test_every_code_has_words(self):
        used = set(re.findall(r'NOVA-\d\d', APP + STEP + (SUITE / "manage.py").read_text(encoding="utf-8")))
        known = set(re.findall(r'"(NOVA-\d\d)" \{ return @\{ title = ', LOG))
        self.assertTrue(used)
        self.assertEqual(used - known, set())

    def test_the_step_writes_before_python_starts_and_always_ends(self):
        start = STEP.index("[System.Diagnostics.Process]::Start($psi)")
        self.assertLess(STEP.index("""Add-Line $answer '{"event":"start"}'"""), start)
        self.assertLess(STEP.index('Write-Log ("The step started.'), start)
        for code in ("NOVA-13", "NOVA-14", "NOVA-15"):
            self.assertIn(f'End-Step "{code}"', STEP)

    def test_the_window_offers_the_three_buttons_and_going_on(self):
        for label in ('"Try again"', '"Copy the details"', '"Open the log"', '"Go on with the install"'):
            self.assertIn(label, APP)
        self.assertNotIn("without an answer", APP)
        self.assertIn("-not $c.installed -and -not $c.pending) { continue }", APP)

    def test_the_new_scripts_go_into_the_pack(self):
        builder = ROOT / "suite-pack" / "build_pack.py"
        if builder.is_file():                                  # the pack builder is not in the public copy
            self.assertIn('"InstallLog.ps1", "RunStep.ps1"', builder.read_text(encoding="utf-8"))

    def test_the_log_hides_keys_pins_and_names(self):
        body = LOG[LOG.index("# another account's profile"):LOG.index("function Start-Log")]
        rules = [(a.replace("''", "'"), re.sub(r"\$(\d)", r"\\\1", b)) for a, b in
                 re.findall(r"\[regex\]::Replace\(\$t, '((?:[^']|'')*)', '([^']*)'\)", body)]
        self.assertEqual(len(rules), body.count("[regex]::Replace"))

        def hide(text):
            for pattern, put in rules:
                text = re.sub(pattern, put, text)
            return text
        self.assertNotIn("2345", hide("typed ABCD-2345 and abcd-2345"))        # a PIN
        for secret in (FAKE_KEY, "123456789:AAAAmadeUpTokenForTestsOnly_abcdEFGH", "pin: K7MX2QPA", '"api_key": "abc12345"',
                       "S-1-5-21-111-222-333-1001", r"C:\Users\Ann Lee\AppData", r"C:\\Users\\Ann Lee\\x", "rohan@example.com",
                       "0f8fad5bd9cb469fa16570867728950e"):
            out = hide("before " + secret + " after")
            for piece in ("MADEUP", "AAAAmade", "K7MX2QPA", "abc12345", "111-222", "Ann", "rohan@", "0f8f"):
                self.assertNotIn(piece, out, secret)
        plain = r"Python said: ERROR: No matching distribution found for onnxruntime==1.20.0 (NOVA-15), exit code 1"
        self.assertEqual(hide(plain), plain)


if __name__ == "__main__":
    unittest.main()
