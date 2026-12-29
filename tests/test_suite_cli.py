"""Open mode, adding an agent, the website plan and the command line. Fakes only; nothing real is run."""
import contextlib
import io
import json
import unittest
from pathlib import Path

from suite import addagent, cli, site
from suite.context import make_ctx
from suite.layout import Layout
from suite.updates import UpdateError, github_latest, newer_tag, update_part_open
from suite.world import HttpReply, Ran

from tests.suite_fakes import FakeWorld, temp_root, write_part
from tests.test_suite_friend import make_zip

TEMPLATE = {"id": "{{id}}", "title": "{{title}}", "about": "An agent called {{title}}.",
            "start": ["pythonw", "agent.py"], "running": {"kind": "process", "value": "pythonw.exe"},
            "platforms": ["windows"]}


def run_cli(args, world, root, stdin="", suite_dir=None):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["--root", str(root)] + args, world=world, stdin=io.StringIO(stdin),
                        suite_dir=suite_dir or Path(root) / "suite")
    return code, out.getvalue()


class OpenModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis", source={"github": "someone/jarvis-voice"}, version="v1.0")
        write_part(self.root, "sb")
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def release(self, tag="v1.2"):
        return {"tag_name": tag, "name": tag, "zipball_url": "https://example.test/zip",
                "assets": []}

    def test_open_mode_has_no_check_and_no_pin(self):
        code, out = run_cli(["check"], self.world, self.root)
        self.assertEqual(code, 0)
        self.assertIn("does not use PIN", out)
        self.assertEqual(self.world.requests, [])
        code, out = run_cli(["activate"], self.world, self.root)
        self.assertEqual(code, 0)
        self.assertEqual(self.world.requests, [])

    def test_newer_tag(self):
        self.assertTrue(newer_tag("v1.10", "v1.9"))
        self.assertFalse(newer_tag("v1.0", "v1.0"))
        self.assertTrue(newer_tag("v2", ""))

    def test_github_latest_and_errors(self):
        self.world.http_handler = lambda *a: HttpReply(200, json.dumps(self.release()).encode())
        self.assertEqual(github_latest(self.world, "someone/jarvis-voice")["tag"], "v1.2")
        self.assertTrue(self.world.requests[0]["url"].startswith("https://api.github.com/repos/someone/"))
        self.world.http_handler = lambda *a: HttpReply(404, b"{}")
        with self.assertRaises(UpdateError):
            github_latest(self.world, "someone/jarvis-voice")

    def test_open_update_copies_over_but_keeps_the_persons_files(self):
        part = make_ctx(self.root, self.world, self.root / "suite").part("jarvis")
        (part.folder / "data").mkdir()
        (part.folder / "data" / "mine.json").write_text("mine", encoding="utf-8")
        (part.folder / "config.toml").write_text("mine", encoding="utf-8")
        archive = make_zip({"repo-abc/suite.json": (part.folder / "suite.json").read_text(), "repo-abc/code.py": "new",
                            "repo-abc/data/x.json": "theirs", "repo-abc/config.toml": "theirs"})

        def handler(method, url, body, headers):
            if "api.github.com" in url:
                return HttpReply(200, json.dumps(self.release()).encode())
            return HttpReply(200, archive)
        self.world.http_handler = handler
        tag = update_part_open(self.world, part, say=lambda *_: None, have="v1.0")
        self.assertEqual(tag, "v1.2")
        self.assertEqual((part.folder / "code.py").read_text(), "new")
        self.assertEqual((part.folder / "data" / "mine.json").read_text(), "mine")
        self.assertEqual((part.folder / "config.toml").read_text(), "mine")
        self.assertFalse((part.folder / "data" / "x.json").exists())

    def serve(self, files):
        archive = make_zip(files)
        self.world.http_handler = lambda method, url, body, headers: HttpReply(
            200, json.dumps(self.release()).encode() if "api.github.com" in url else archive)

    def test_an_open_update_runs_the_releases_new_setup_step(self):
        old, new = ["python", "scripts/get.py"], ["python", "scripts/get.py", "--later"]
        data = write_part(self.root, "jarvis", source={"github": "someone/jarvis-voice"}, version="v1.0", setup=[old])
        self.assertEqual(run_cli(["apply", "--select", "jarvis"], self.world, self.root)[0], 0)
        self.serve({"repo-abc/suite.json": json.dumps({**data, "setup": [old, new]})})
        self.world.ran.clear()
        code, out = run_cli(["update"], self.world, self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual([r["argv"][1:] for r in self.world.ran if "scripts/get.py" in r["argv"]], [new[1:]])

    def test_a_release_for_another_part_or_with_a_broken_suite_json_changes_nothing(self):
        part = make_ctx(self.root, self.world, self.root / "suite").part("jarvis")
        good = json.loads((part.folder / "suite.json").read_text())
        for bad in (json.dumps({**good, "id": "not-jarvis"}), json.dumps({"id": "jarvis"}), "{"):
            self.serve({"repo-abc/suite.json": bad, "repo-abc/code.py": "new"})
            with self.assertRaises(UpdateError):
                update_part_open(self.world, part, say=lambda *_: None, have="v1.0")
            self.assertFalse((part.folder / "code.py").exists())

    def test_a_copy_that_fails_part_way_is_plain_words_not_a_traceback(self):
        # on Windows a file the running part holds open stops the copy; here, a file where the release has a folder
        part = make_ctx(self.root, self.world, self.root / "suite").part("jarvis")
        (part.folder / "lib").write_text("a file where the release has a folder", encoding="utf-8")
        self.serve({"repo-abc/suite.json": (part.folder / "suite.json").read_text(), "repo-abc/lib/x.py": "new"})
        code, out = run_cli(["update"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("Stop Jarvis in the Nova window and press Update again", out)

    def test_a_source_may_be_the_repository_address(self):
        write_part(self.root, "jarvis", source={"github": "https://github.com/someone/jarvis-voice"}, version="v1.0")
        part = make_ctx(self.root, self.world, self.root / "suite").part("jarvis")
        self.serve({"repo-abc/suite.json": (part.folder / "suite.json").read_text(), "repo-abc/code.py": "new"})
        self.assertEqual(update_part_open(self.world, part, say=lambda *_: None, have="v1.0"), "v1.2")
        self.assertIn("/repos/someone/jarvis-voice/releases/latest", self.world.requests[0]["url"])

    def test_up_to_date_does_nothing(self):
        part = make_ctx(self.root, self.world, self.root / "suite").part("jarvis")
        self.world.http_handler = lambda *a: HttpReply(200, json.dumps(self.release("v1.0")).encode())
        self.assertIsNone(update_part_open(self.world, part, say=lambda *_: None, have="v1.0"))

    def test_update_cli_status_offline_asks_nobody(self):
        code, out = run_cli(["update", "--status", "--json", "--offline"], self.world, self.root)
        self.assertEqual(code, 0)
        self.assertEqual(self.world.requests, [])
        self.assertEqual(json.loads(out)["parts"][0]["id"], "jarvis")


class OpenUpdateFindsThePartTests(unittest.TestCase):
    """A repository that holds several parts (the agents': "Equity Intelligence skill/", "Orchestrator/") is matched
    by the id in each suite.json, not by a folder named after the id. A SuitePack zip on a release works the same."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        self.equity = write_part(self.root / "agents", "Equity Intelligence skill", id="equity-intelligence",
                                 source={"github": "someone/pc-agents"})
        self.orch = write_part(self.root / "agents", "Orchestrator", id="orchestrator",
                               source={"github": "someone/pc-agents"})
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def serve(self, files, assets=()):
        release = {"tag_name": "v0.2.0", "name": "v0.2.0", "zipball_url": "https://example.test/zip",
                   "assets": list(assets)}
        archive = make_zip(files)
        self.world.http_handler = lambda m, url, b, h: HttpReply(
            200, json.dumps(release).encode() if "api.github.com" in url else archive)

    def test_each_agent_gets_its_own_folder_from_the_release(self):
        self.serve({
            "owner-pc-agents-1a2b/README.md": "the repository",
            "owner-pc-agents-1a2b/Equity Intelligence skill/suite.json": json.dumps(self.equity),
            "owner-pc-agents-1a2b/Equity Intelligence skill/agent.py": "equity, new",
            "owner-pc-agents-1a2b/Orchestrator/suite.json": json.dumps(self.orch),
            "owner-pc-agents-1a2b/Orchestrator/agent.py": "orchestrator, new",
        })
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        for pid, words in (("equity-intelligence", "equity, new"), ("orchestrator", "orchestrator, new")):
            part = ctx.part(pid)
            self.assertEqual(update_part_open(self.world, part, say=lambda *_: None, have="v0.1.0"), "v0.2.0")
            self.assertEqual((part.folder / "agent.py").read_text(), words)
            self.assertFalse((part.folder / "README.md").exists())

    def test_a_suitepack_zip_on_the_release_works_too(self):
        self.serve({"SuitePack/suite/__main__.py": "the suite",
                    "SuitePack/agents/Orchestrator/suite.json": json.dumps(self.orch),
                    "SuitePack/agents/Orchestrator/agent.py": "orchestrator, from the pack"},
                   assets=[{"name": "SuitePack-windows.zip", "browser_download_url": "https://example.test/pack"}])
        part = make_ctx(self.root, self.world, self.root / "suite").part("orchestrator")
        self.assertEqual(update_part_open(self.world, part, say=lambda *_: None, have="v0.1.0"), "v0.2.0")
        self.assertEqual((part.folder / "agent.py").read_text(), "orchestrator, from the pack")
        self.assertEqual(self.world.requests[-1]["url"], "https://example.test/pack")

    def test_a_release_without_the_part_changes_nothing(self):
        write_part(self.root / "agents", "Weather", id="weather", source={"github": "someone/pc-agents"})
        self.serve({"owner-pc-agents-1a2b/Orchestrator/suite.json": json.dumps(self.orch)})
        part = make_ctx(self.root, self.world, self.root / "suite").part("weather")
        before = sorted(p.name for p in part.folder.iterdir())
        with self.assertRaises(UpdateError):
            update_part_open(self.world, part, say=lambda *_: None, have="v0.1.0")
        self.assertEqual(sorted(p.name for p in part.folder.iterdir()), before)


class OpenStatusForTheWindowTests(unittest.TestCase):
    """The window reads version and newer from `update --status --json` in both modes. With no part that names its
    repository, it hides Update and shows how to update by hand."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        (self.root / "pack_version.json").write_text(json.dumps({"version": "20261202.120000", "label": "1.0"}),
                                                     encoding="utf-8")
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def status(self, *extra):
        return json.loads(run_cli(["update", "--status", "--json", *extra], self.world, self.root)[1])

    def test_offline_shows_the_pack_label_and_nothing_newer(self):
        write_part(self.root, "jarvis", source={"github": "someone/jarvis-voice"}, version="v1.0")
        data = self.status("--offline")
        self.assertEqual((data["mode"], data["version"], data["newer"], data["can_update"]), ("open", "1.0", "", True))
        self.assertEqual(self.world.requests, [])

    def test_a_newer_release_is_named(self):
        write_part(self.root, "jarvis", source={"github": "someone/jarvis-voice"}, version="v1.0")
        self.world.http_handler = lambda *a: HttpReply(200, json.dumps(
            {"tag_name": "v1.2", "zipball_url": "https://example.test/zip"}).encode())
        self.assertEqual(self.status()["newer"], "Jarvis v1.2")

    def test_no_source_hides_update_and_says_how(self):
        write_part(self.root, "jarvis")
        data = self.status()
        self.assertFalse(data["can_update"])
        self.assertIn("download the newest Nova", data["how"])
        code, out = run_cli(["update"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("start the Nova installer again", out)
        self.assertNotIn("No part names", out)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis", keys=[{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "Thinks."}])
        write_part(self.root, "macthing", platforms=["mac"])
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def test_parts_json_marks_what_runs_here(self):
        code, out = run_cli(["parts", "--json"], self.world, self.root)
        data = json.loads(out)
        runs = {p["id"]: p["runs_here"] for p in data["parts"]}
        self.assertEqual(runs, {"jarvis": True, "macthing": False})
        self.assertEqual(data["mode"], "open")

    def test_plan_json_has_steps_and_a_skip_note(self):
        code, out = run_cli(["plan", "--json", "--select", "jarvis", "macthing"], self.world, self.root)
        data = json.loads(out)
        self.assertEqual(data["selected"], ["jarvis"])
        self.assertEqual(len(data["skipped"]), 1)
        self.assertTrue(data["steps"])
        self.assertEqual(self.world.ran, [])

    def test_set_key_reads_stdin_and_never_prints_it(self):
        code, out = run_cli(["set-key", "ANTHROPIC_API_KEY"], self.world, self.root, stdin="sk-abc\n")
        self.assertEqual(code, 0)
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], "sk-abc")
        self.assertNotIn("sk-abc", out)
        code, out = run_cli(["set-key", "UNKNOWN_KEY"], self.world, self.root, stdin="x\n")
        self.assertEqual(code, 1)

    def test_apply_records_the_platform_and_runs_through_the_world(self):
        self.world.run_hook = None
        code, out = run_cli(["apply", "--select", "jarvis", "macthing"], self.world, self.root)
        data = json.loads((self.root / "data" / "install.json").read_text(encoding="utf-8"))
        self.assertEqual(data["platform"], "windows")
        self.assertEqual(data["selected"], ["jarvis"])
        self.assertIn("Macthing is skipped", out)                       # the plain skip note
        self.assertTrue(any(r["argv"][1:3] == ["-m", "venv"] for r in self.world.ran))

    def test_platform_recorded_at_install_wins_later(self):
        run_cli(["apply", "--select", "jarvis"], self.world, self.root)
        other = FakeWorld(platform="mac")
        ctx = make_ctx(self.root, other, self.root / "suite")
        self.assertEqual(ctx.platform, "windows")

    def test_apply_with_nothing_to_set_up_says_so(self):
        code, out = run_cli(["apply", "--select", "macthing"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("mac only", out)
        self.assertNotIn("Everything is set up", out)
        self.assertFalse((self.root / "data" / "install.json").exists())

    def test_an_unknown_part_name_is_plain_words(self):
        for cmd in ("plan", "apply"):
            code, out = run_cli([cmd, "--select", "nope"], self.world, self.root)
            self.assertEqual(code, 1)
            self.assertIn("There is no part called 'nope'", out)

    def test_start_unknown_part(self):
        code, out = run_cli(["start", "nope"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("no part", out)

    def test_status_and_checks_json(self):
        run_cli(["apply", "--select", "jarvis"], self.world, self.root)
        code, out = run_cli(["status", "--json"], self.world, self.root)
        self.assertEqual(json.loads(out)["parts"][0]["id"], "jarvis")
        code, out = run_cli(["checks", "--json"], self.world, self.root)
        self.assertTrue(any(c["id"] == "key:ANTHROPIC_API_KEY" for c in json.loads(out)))


class WindowsPipeTests(unittest.TestCase):
    """On Windows, Python 3.12 to 3.14 writes a pipe in the ANSI code page (cp1252), and the installer and the window
    run it with -E, which ignores PYTHONIOENCODING and PYTHONUTF8. A part title outside cp1252 crashed `status --json`
    (UnicodeEncodeError), and the window then said it could not read its own status."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "demo", title="D\u00e9mo \u2713", about="Notes \U0001F389 \u092e\u094c\u0938\u092e")
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def run_ansi(self, args):
        raw = io.BytesIO()
        pipe = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        with contextlib.redirect_stdout(pipe):
            code = cli.main(["--root", str(self.root)] + args, world=self.world, stdin=io.StringIO(""),
                            suite_dir=self.root / "suite")
            pipe.flush()
        return code, raw.getvalue().decode("cp1252")

    def test_json_survives_an_ansi_pipe_and_keeps_every_character(self):
        run_cli(["apply", "--select", "demo"], self.world, self.root)
        for args in (["status", "--json"], ["parts", "--json"]):
            code, out = self.run_ansi(args)
            self.assertEqual(code, 0, args)
            self.assertTrue(out.isascii())
            self.assertEqual(json.loads(out)["parts"][0]["title"], "D\u00e9mo \u2713")

    def test_plain_words_survive_an_ansi_pipe(self):
        code, out = self.run_ansi(["parts"])
        self.assertEqual(code, 0)
        self.assertIn("D\u00e9mo", out)


class AddAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        self.layout = Layout(self.root, self.root / "suite")

    def tearDown(self):
        self.tmp.cleanup()

    def template(self):
        d = self.root / "agents" / "_template"
        d.mkdir(parents=True)
        (d / "suite.json").write_text(json.dumps(TEMPLATE), encoding="utf-8")
        (d / "README.md").write_text("# {{title}} ({{id}})\n", encoding="utf-8")
        (d / "{{id}}.txt").write_text("name: {{id}}", encoding="utf-8")
        return d

    def test_plain_error_without_a_template(self):
        with self.assertRaises(addagent.AddAgentError) as cm:
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None)
        self.assertIn("template", str(cm.exception))
        self.assertFalse((self.root / "agents" / "weather").exists())

    def test_copies_and_fills_the_names(self):
        self.template()
        # a double quote is refused since 2026-12-02 (it ended a string in agent.py); an apostrophe is fine
        folder = addagent.add_agent(self.layout, "weather", "Joe's Weather (Watcher)", say=lambda *_: None)
        data = json.loads((folder / "suite.json").read_text(encoding="utf-8"))
        self.assertEqual((data["id"], data["title"]), ("weather", "Joe's Weather (Watcher)"))
        self.assertIn("weather", (folder / "README.md").read_text(encoding="utf-8"))
        self.assertTrue((folder / "weather.txt").exists())
        self.assertFalse(any("{{" in p.name for p in folder.rglob("*")))
        ctx = make_ctx(self.root, FakeWorld(), self.root / "suite")
        self.assertIn("weather", [p.id for p in ctx.parts])

    def test_bad_ids_and_duplicates_are_refused(self):
        self.template()
        for bad in ("Bad Id", "", "../x", "data", "9lives"):
            with self.assertRaises(addagent.AddAgentError):
                addagent.add_agent(self.layout, bad, "T", say=lambda *_: None)
        addagent.add_agent(self.layout, "one", "One", say=lambda *_: None)
        with self.assertRaises(addagent.AddAgentError):
            addagent.add_agent(self.layout, "one", "One", say=lambda *_: None)
        with self.assertRaises(addagent.AddAgentError):
            addagent.add_agent(self.layout, "ok-id", "", say=lambda *_: None)

    def test_a_bad_template_leaves_nothing_behind(self):
        d = self.template()
        (d / "suite.json").write_text(json.dumps({**TEMPLATE, "platforms": []}), encoding="utf-8")
        with self.assertRaises(addagent.AddAgentError):
            addagent.add_agent(self.layout, "weather", "W", say=lambda *_: None)
        self.assertFalse((self.root / "agents" / "weather").exists())

    def test_cli_add_agent(self):
        code, out = run_cli(["add-agent", "x", "X"], FakeWorld(), self.root)
        self.assertEqual(code, 1)
        self.assertIn("template", out)


class WindowButtonsTests(unittest.TestCase):
    """A Jarvis-only pack has no agents: the window hides "Add an agent" and "My agent website", and add-agent does
    not tell the person to update (an update cannot add the agents)."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis")
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def flags(self):
        data = json.loads(run_cli(["status", "--json"], self.world, self.root)[1])
        return data["can_add_agent"], data["can_make_site"]

    def test_no_agents_no_agent_buttons(self):
        self.assertEqual(self.flags(), (False, False))
        code, out = run_cli(["add-agent", "weather-watcher", "Weather Watcher"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("includes the agents", out)
        self.assertNotIn("Update the Suite", out)

    def test_with_the_agents_both_buttons(self):
        (self.root / "agents" / "_template").mkdir(parents=True)
        (self.root / "agents" / "_template" / "suite.json").write_text(json.dumps(TEMPLATE), encoding="utf-8")
        cloud = self.root / "agents" / "_shared" / "cloud"
        cloud.mkdir(parents=True)
        self.assertEqual(self.flags(), (True, False))         # the site needs the agents' deploy tool
        (cloud / "deploy_friend.py").write_text("# the agents' tool\n", encoding="utf-8")
        self.assertEqual(self.flags(), (True, True))


class QuickStatusTests(unittest.TestCase):
    """The window looks every 8 seconds. One `status --json` now carries the setup checks too (one Python start, not
    two), and --quick trusts install.json for the tasks instead of one schtasks run per task."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        write_part(self.root, "jarvis", at_sign_in=True)
        self.world = FakeWorld()
        run_cli(["apply", "--select", "jarvis"], self.world, self.root)
        self.asked = []
        real = self.world.task_exists
        self.world.task_exists = lambda name: self.asked.append(name) or real(name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_carries_the_checks(self):
        data = json.loads(run_cli(["status", "--json"], self.world, self.root)[1])
        checks = json.loads(run_cli(["checks", "--json"], self.world, self.root)[1])
        self.assertEqual(data["checks"], checks)
        self.assertTrue(self.asked)

    def test_quick_asks_task_scheduler_nothing(self):
        data = json.loads(run_cli(["status", "--json", "--quick"], self.world, self.root)[1])
        self.assertEqual(self.asked, [])
        task = next(c for c in data["checks"] if c["id"] == "task:jarvis")
        self.assertEqual(task["status"], "OK")


class SiteTests(unittest.TestCase):
    """The Suite hands My agent website over to the agents' own deploy_friend.py, which knows the agents' wrangler.toml
    example, builds the pages and writes the secret.json their publisher reads. Before, the Suite ran its own
    `npx wrangler deploy` in a folder with no wrangler.toml, and saved settings nothing read."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        self.layout = Layout(self.root, self.root / "suite")
        self.cloud = self.root / "agents" / "_shared" / "cloud"
        self.cloud.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_asks_the_agents_tool_and_runs_nothing_else(self):
        (self.cloud / "deploy_friend.py").write_text("# the agents' tool\n", encoding="utf-8")
        world = FakeWorld()
        world.run_hook = lambda argv, cwd, inp: Ran(0, "1. Check Node.js\n2. Sign in\n") if "--plan" in argv else None
        code, out = run_cli(["site", "--plan"], world, self.root)
        self.assertEqual(code, 0)
        self.assertIn("Sign in", out)
        self.assertEqual([r["argv"][1:] for r in world.ran], [["deploy_friend.py", "--plan"]])
        self.assertEqual(world.ran[0]["cwd"], str(self.cloud))
        self.assertEqual(world.live, [])

    def test_run_hands_the_console_to_the_agents_tool(self):
        (self.cloud / "deploy_friend.py").write_text("# the agents' tool\n", encoding="utf-8")
        world = FakeWorld()
        site.run(self.layout, world, say=lambda *_: None)
        self.assertEqual([argv[1:] for argv in world.live], [["deploy_friend.py"]])
        self.assertEqual(world.ran, [])                       # no wrangler call of the Suite's own
        self.assertEqual(world.env, {})                       # and no settings that nothing reads
        world.live_code = 1
        with self.assertRaises(site.SiteError):
            site.run(self.layout, world, say=lambda *_: None)
        code, out = run_cli(["site"], world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("Run My agent website again", out)

    def test_without_the_agents_tool_it_says_so(self):
        world = FakeWorld()
        with self.assertRaises(site.SiteError) as cm:
            site.run(self.layout, world, say=lambda *_: None)
        self.assertIn("deploy_friend.py", str(cm.exception))
        self.assertEqual(world.live, [])
        code, out = run_cli(["site", "--plan"], world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("not part of this install", out)


class NoPartsTests(unittest.TestCase):
    """A stranger runs the Suite from a copy of Jarvis's own code (its suite.json sits at the top, not in a part
    folder), or from a half-unzipped pack. The Suite says why nothing is listed instead of showing an empty list."""

    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_copy_of_one_apps_code_is_named_as_such(self):
        (self.root / "suite.json").write_text(json.dumps(TEMPLATE), encoding="utf-8")
        code, out = run_cli(["parts"], self.world, self.root)
        self.assertEqual(code, 0)
        self.assertIn("not a Suite pack", out)
        self.assertIn("SuitePack-windows.zip", out)
        data = json.loads(run_cli(["parts", "--json"], self.world, self.root)[1])
        self.assertEqual(data["parts"], [])
        self.assertIn("not a Suite pack", data["hint"])

    def test_an_empty_folder_says_how_a_pack_looks(self):
        code, out = run_cli(["plan"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("one folder per part", out)
        code, out = run_cli(["apply"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertEqual(self.world.ran, [])
        self.assertFalse((self.root / "data" / "install.json").exists())

    def test_a_found_part_has_no_hint(self):
        write_part(self.root, "jarvis")
        data = json.loads(run_cli(["parts", "--json"], self.world, self.root)[1])
        self.assertEqual(data["hint"], "")


if __name__ == "__main__":
    unittest.main()
