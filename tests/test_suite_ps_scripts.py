"""The Suite's PowerShell and .cmd files cannot run here (no Windows, no WPF), so these read their text: plain ASCII
(Windows PowerShell 5.1), brackets that close, a window description (XAML) that parses and names every control the
script looks up, and only "python -m suite" commands that exist. A Windows run is still needed (see suite/README.md)."""
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from suite import cli

ROOT = Path(__file__).resolve().parent.parent
SUITE = ROOT / "suite"
SCRIPTS = sorted(SUITE.glob("*.ps1"))
PAIRS = {"(": ")", "{": "}", "[": "]"}


def code_only(text: str) -> str:
    """The text with comments, strings and here-strings blanked out (a small PowerShell reader, enough for brackets)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("<#", i):
            j = text.find("#>", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith('@"', i) or text.startswith("@'", i):
            q = text[i + 1]
            j = text.find("\n" + q + "@", i + 2)
            if j < 0:
                raise AssertionError("a here-string that never ends")
            out.append(" ")
            i = j + 3
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if text[j] == "'" and j + 1 < n and text[j + 1] == "'":
                    j += 2
                    continue
                if text[j] == "'":
                    break
                j += 1
            out.append("''")
            i = j + 1
            continue
        if c == '"':
            j = i + 1
            depth = 0
            while j < n:
                if text[j] == "`":
                    j += 2
                    continue
                if text.startswith("$(", j):
                    depth += 1
                elif text[j] == ")" and depth:
                    depth -= 1
                elif text[j] == '"' and not depth:
                    break
                j += 1
            out.append('""')
            i = j + 1
            continue
        if c == "`":
            out.append("  ")
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def unbalanced(code: str) -> str:
    stack = []
    for line_no, line in enumerate(code.split("\n"), 1):
        for c in line:
            if c in PAIRS:
                stack.append((c, line_no))
            elif c in PAIRS.values():
                if not stack or PAIRS[stack[-1][0]] != c:
                    return f"{c} on line {line_no} closes nothing"
                stack.pop()
    return f"{stack[-1][0]} from line {stack[-1][1]} never closes" if stack else ""


def xaml_of(text: str) -> str:
    start = text.index('$xaml = @"\n') + len('$xaml = @"\n')
    return text[start:text.index('\n"@', start)]


class PlainTextTests(unittest.TestCase):
    def test_every_script_is_ascii_and_its_brackets_close(self):
        self.assertTrue(SCRIPTS)
        for path in SCRIPTS + sorted(SUITE.glob("*.cmd")):
            raw = path.read_bytes()
            self.assertTrue(all(b < 128 for b in raw), f"{path.name} has a character past plain ASCII")
            if path.suffix == ".ps1":
                self.assertEqual(unbalanced(code_only(raw.decode("ascii"))), "", path.name)

    def test_the_reader_notices_a_missing_bracket(self):
        self.assertEqual(unbalanced(code_only("if ($a) { 'x}' # }\n")), "{ from line 1 never closes")
        self.assertEqual(unbalanced(code_only('$t = "a $(1 + (2)) }"; @(1, 2)\n')), "")


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.app = (SUITE / "SuiteApp.ps1").read_text(encoding="ascii")

    def test_the_window_description_parses_and_names_what_the_script_looks_up(self):
        tree = ET.fromstring(xaml_of(self.app))
        x = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"
        named = {el.get(x) for el in tree.iter() if el.get(x)}
        # a sensible size in the middle of the screen, not a nearly empty full screen (design note)
        self.assertIsNone(tree.get("WindowState"))
        self.assertEqual((tree.get("Width"), tree.get("WindowStartupLocation")), ("1100", "CenterScreen"))
        self.assertLessEqual(int(tree.get("MinWidth")), 1366)
        self.assertLessEqual(int(tree.get("MinHeight")), 768)
        looked_up = re.search(r'foreach \(\$name in @\((.*?)\)\) \{', self.app, re.S).group(1)
        wanted = set(re.findall(r'"([A-Za-z]+)"', looked_up))
        self.assertEqual(wanted - named, set())
        used = set(re.findall(r"\$ui([A-Z][A-Za-z]+)", self.app))
        self.assertEqual(used - wanted, set())
        for page in ("ChoosePage", "KeysPage", "InstallPage", "DashPage"):
            self.assertIn(page, named)

    def test_every_suite_command_the_window_runs_exists(self):
        commands = set()
        for m in re.finditer(r'@\("([a-z][a-z-]+)"', self.app):
            commands.add(m.group(1))
        commands |= set(re.findall(r"Run-Json ([a-z][a-z-]+)", self.app))
        commands |= set(re.findall(r'Run-InConsole \(?"([a-z][a-z-]+)', self.app))
        commands -= {"u"}              # "-u" is Python's own flag
        known = set(cli._parser()._subparsers._group_actions[0].choices)
        self.assertTrue({"needs", "test-key", "save-keys", "install", "dashboard", "remove", "remove-all", "activate",
                         "parts", "preflight", "open", "update", "todo", "fix"} <= commands, commands)
        self.assertEqual(commands - known - {"NoProfile"}, set())

    def test_a_key_goes_on_standard_input_never_the_command_line(self):
        self.assertRegex(self.app, r'Start-Call \$script:where @\("test-key", \$row\.env, "--json"\) \(\$value \+ "`n"\)')
        self.assertRegex(self.app, r'Start-Call "root" @\("save-keys", "--json"\) \(\$payload \+ "`n"\)')
        self.assertRegex(self.app, r'Start-Call "root" @\("activate", "--json"\) \(\$uiPinText\.Text\.Trim\(\) \+ "`n"\)')
        self.assertIn("$psi.RedirectStandardInput = $true", self.app)
        self.assertNotIn("Password +", self.app.replace("$row.box.Password.Trim()", ""))

    def test_long_jobs_run_in_the_background_with_an_answer_file(self):
        self.assertIn('"--answer-file", $file', self.app)
        self.assertIn('$psi.Verb = "runas"', self.app)
        self.assertIn('"suite\\RunStep.ps1"', self.app)
        self.assertNotIn("-EncodedCommand", self.app)      # antivirus programs stop it, and it had to be short
        self.assertIn("ReadToEndAsync()", self.app)
        self.assertIn("FromMilliseconds(250)", self.app)
        self.assertNotIn("WaitForExit", self.app.split("$xaml = @")[1])      # only the uninstall question waits

    def test_a_removal_leaves_the_folder_it_deletes(self):
        part = self.app[self.app.index("if ($Uninstall) {"):self.app.index("$xaml = @")]
        self.assertLess(part.index("SetCurrentDirectory($env:TEMP)"), part.index("Start-Answer-Process"))


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.ps1 = (SUITE / "Install-Suite.ps1").read_text(encoding="ascii")
        self.cmd = (SUITE / "Install-Nova.cmd").read_text(encoding="ascii")

    def test_a_double_click_opens_the_window(self):
        self.assertIn("[switch]$Window", self.ps1)
        self.assertIn("[switch]$CopyOnly", self.ps1)
        launch = self.cmd.index('-File "%HERE%Install-Suite.ps1" -Window')
        self.assertLess(self.cmd.index('if not exist "%HERE%Install-Suite.ps1"'), launch)
        self.assertLess(launch, self.cmd.index("fltmc"))
        self.assertIn('if "%~1"=="" (', self.cmd)
        self.assertIn("-WindowStyle Hidden", self.cmd[self.cmd.index('if "%~1"==""'):launch])

    def test_the_window_switches_come_before_the_console_install(self):
        self.assertLess(self.ps1.index("if ($CopyOnly) {"), self.ps1.index("\ntry {\nSay \"Nova installer\""))
        self.assertLess(self.ps1.index("if ($Window) {"), self.ps1.index("\ntry {\nSay \"Nova installer\""))
        self.assertIn('-Pack $pack -Target $Target -Python $script:py', self.ps1)

    def test_shortcuts_come_from_the_suite_and_refresh_on_every_update(self):
        body = self.ps1[self.ps1.index("function Make-Shortcuts"):]
        self.assertLess(body.index("Suite shortcuts --desktop"), body.index("Get-SuiteLink $lnk"))
        self.assertIn("Suite register-uninstall", body)


if __name__ == "__main__":
    unittest.main()
