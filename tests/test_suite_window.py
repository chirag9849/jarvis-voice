"""The friend-first window's commands: choose apps, keys and details, the install with progress, the dashboard, the
To do list, icons, shortcuts, the Windows Settings entry and removing. A fake World only: no network, no registry,
no tasks, no real shortcuts. Every key here is made up."""
import contextlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path

from jarvis import control_start
from suite import cli, contract, friend, icons, keytest, manage, status
from suite.context import make_ctx
from suite.state import State
from suite.world import HttpReply, NetworkError

from tests.suite_fakes import FakeService, FakeWorld, friend_files, have_crypto, make_key, temp_root, write_part

FAKE_KEY = "sk-ant-test-0000-MADEUP-not-a-real-key-ZZZZ"
FAKE_TG = "123456789:AAAAmadeUpTokenForTestsOnly_abcdEFGH"
DESKTOP = "C:\\Users\\Ann\\Desktop"
ROOT = Path(__file__).resolve().parents[1]
PROGRAMS = "C:\\Users\\Ann\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs"

JKEYS = [{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "Thinks.", "name": "Claude API key",
          "test": "anthropic", "get_url": "https://console.anthropic.com/settings/keys"},
         {"env": "TG_TOKEN", "need": "optional", "why": "Phone.", "test": "telegram"}]
GKEYS = [{"env": "ANTHROPIC_API_KEY", "need": "optional", "why": "Reads mail."}]
INPUTS = [{"env": "GUARD_BRAVE_EXE", "label": "Browser", "kind": "file", "need": "optional",
           "why": "Leave empty if it is in the usual place."},
          {"env": "GUARD_CITY", "label": "Your city", "kind": "choice", "need": "required", "why": "Weather.",
           "choices": ["Delhi", "Mumbai"], "default": "Delhi"}]


def run_cli(args, world, root, stdin=""):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["--root", str(root)] + args, world=world, stdin=io.StringIO(stdin),
                        suite_dir=Path(root) / "suite")
    return code, out.getvalue()


def as_windows(pairs):
    """Windows PowerShell 5.1 cannot read a line with an empty name, or with two names that differ only in case."""
    names = [k.lower() for k, _ in pairs]
    if "" in names or len(set(names)) != len(names):
        raise ValueError(f"Windows PowerShell 5.1 cannot read these names: {[k for k, _ in pairs]}")
    return dict(pairs)


def json_lines(text):
    return [json.loads(line, object_pairs_hook=as_windows) for line in text.splitlines() if line.startswith("{")]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        (self.root / "suite" / "__main__.py").write_text("", encoding="utf-8")
        write_part(self.root, "jarvis", title="Jarvis", at_sign_in=True, default_on=True, keys=JKEYS,
                   running={"kind": "mutex", "value": "Local\\J"}, stop={"kind": "event", "value": "Local\\JStop"},
                   after_install=[{"id": "voice", "label": "Set up your voice", "run": ["python", "-m", "enroll"],
                                   "done": "data/voiceprint.npz", "stop_first": True}])
        write_part(self.root, "hub", title="Hub", keys=GKEYS, inputs=INPUTS, page="http://127.0.0.1:8781/",
                   running={"kind": "port", "value": 8781},
                   after_install=[{"id": "google", "label": "Sign in to Google", "run": ["python", "-m", "g"]}])
        write_part(self.root, "watch", title="Watch", needs=["hub"], running={"kind": "mutex", "value": "Local\\W"})
        self.world = FakeWorld()
        self.world.run_hook = self.make_venv

    def make_venv(self, argv, cwd, inp):
        if argv[1:3] == ["-m", "venv"]:
            layout = self.ctx().layout
            pid = Path(argv[3]).name
            py = layout.venv_python(pid, "windows")
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("", encoding="utf-8")
            py.with_name("pythonw.exe").write_text("", encoding="utf-8")
            (layout.venv(pid) / "pyvenv.cfg").write_text("home = C:\\Python312\n")
        return None

    def tearDown(self):
        self.tmp.cleanup()

    def ctx(self):
        return make_ctx(self.root, self.world, self.root / "suite")

    def install(self, parts="jarvis,hub,watch", shortcuts=True):
        args = ["install", "--parts", parts, "--progress-json"]
        if shortcuts:
            args += ["--desktop", DESKTOP, "--programs", PROGRAMS]
        return run_cli(args, self.world, self.root)


class ContractTests(unittest.TestCase):
    def base(self, **over):
        data = {"id": "a", "title": "A", "about": "x", "start": ["pythonw", "a.py"],
                "running": {"kind": "mutex", "value": "Local\\A"}, "platforms": ["windows"]}
        data.update(over)
        return data

    def test_new_fields_are_read(self):
        with temp_root() as tmp:
            Path(tmp, "a.ico").write_bytes(b"\0\0\1\0")
            p = contract.validate(self.base(icon="a.ico", page="http://127.0.0.1:8781/", inputs=INPUTS[:1],
                                            after_install=[{"id": "x", "label": "Do it", "run": ["python", "x.py"]}],
                                            keys=JKEYS), Path(tmp))
        self.assertEqual(p.icon, "a.ico")
        self.assertEqual(p.page, "http://127.0.0.1:8781/")
        self.assertEqual(p.inputs[0]["kind"], "file")
        self.assertEqual(p.keys[0]["test"], "anthropic")

    def test_old_suite_json_has_empty_new_fields(self):
        p = contract.validate(self.base(), Path("."))
        self.assertEqual((p.icon, p.page, p.inputs, p.after_install), ("", "", [], []))

    def test_bad_new_fields_are_refused(self):
        bad = [{"icon": "a.png"}, {"icon": "../x.ico"}, {"page": "https://example.com/"},
               {"keys": [{**JKEYS[0], "test": "somewhere"}]}, {"keys": [{**JKEYS[0], "get_url": "http://x.test/"}]},
               {"inputs": [{**INPUTS[1], "default": "Pune"}]}, {"inputs": [{**INPUTS[0], "kind": "password"}]},
               {"inputs": [{**INPUTS[0], "env": "ANTHROPIC_API_KEY"}], "keys": JKEYS[:1]},
               {"after_install": [{"id": "x", "label": "x"}]},
               {"after_install": [{"id": "x", "label": "x", "run": ["python"], "stop_first": "yes"}]},
               {"after_install": [{"id": "x", "label": "x", "run": ["python"], "done": "../x"}]},
               {"without_keys": True}, {"without_keys": " "}, {"id": "suite"}]
        for over in bad:
            with self.subTest(over=over), self.assertRaises(contract.ContractError):
                contract.validate(self.base(**over), Path("."))

    def test_jarvis_own_suite_json_is_valid_and_has_the_window_fields(self):
        here = Path(__file__).resolve().parent.parent
        p = contract.validate(json.loads((here / "suite.json").read_text(encoding="utf-8")), here)
        self.assertEqual(p.icon, "assets/jarvis.ico")
        self.assertTrue((here / p.icon).is_file())
        self.assertEqual(p.keys[0]["test"], "anthropic")
        self.assertEqual(p.after_install[0]["run"], ["python", "-m", "jarvis.enroll"])
        self.assertTrue(p.at_sign_in)
        self.assertEqual(p.without_keys, "Without a Claude key, Jarvis only does simple orders, such as the time or opening an app.")
        self.assertIn(f'$script:withoutKey = "{p.without_keys}"', window_text())      # the install page says the same


class KeyTestTests(unittest.TestCase):
    def setUp(self):
        self.world = FakeWorld()

    def answer(self, status_, body=b"{}"):
        self.world.http_handler = lambda m, u, b, h: HttpReply(status_, body)

    def test_anthropic_answers(self):
        for code, result in ((200, "ok"), (401, "bad"), (403, "bad"), (429, "busy"), (529, "busy"), (500, "error")):
            self.answer(code)
            got = keytest.check_key(self.world, "anthropic", FAKE_KEY)
            self.assertEqual(got["result"], result)
        req = self.world.requests[0]
        self.assertEqual(req["url"], "https://api.anthropic.com/v1/models?limit=1")
        self.assertEqual(req["headers"]["x-api-key"], FAKE_KEY)
        self.assertNotIn(FAKE_KEY, req["url"])

    def test_offline_shape_empty_and_no_test(self):
        self.world.http_handler = lambda *a: (_ for _ in ()).throw(NetworkError("down"))
        self.assertEqual(keytest.check_key(self.world, "elevenlabs", "abc123")["result"], "offline")
        self.assertTrue(keytest.check_key(self.world, "elevenlabs", "abc123")["usable"])
        self.assertEqual(keytest.check_key(self.world, "telegram", "not a token")["result"], "shape")
        self.assertEqual(keytest.check_key(self.world, "anthropic", "  ")["result"], "empty")
        self.assertEqual(keytest.check_key(self.world, "", "anything")["result"], "no_test")
        self.assertEqual(len(self.world.requests), 2)        # only the two elevenlabs tries left the PC

    def test_telegram(self):
        self.answer(200, b'{"ok": true}')
        self.assertEqual(keytest.check_key(self.world, "telegram", FAKE_TG)["result"], "ok")
        self.answer(404)
        self.assertEqual(keytest.check_key(self.world, "telegram", FAKE_TG)["result"], "bad")
        self.assertEqual(self.world.requests[0]["url"], f"https://api.telegram.org/bot{FAKE_TG}/getMe")


class IconTests(unittest.TestCase):
    def test_tile_is_a_valid_ico_with_png_frames(self):
        ico, png = icons.tile("Second Brain", "second-brain")
        reserved, kind, count = struct.unpack("<HHH", ico[:6])
        self.assertEqual((reserved, kind), (0, 1))
        self.assertGreaterEqual(count, 3)
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertEqual(icons.tile("Second Brain", "second-brain"), (ico, png))     # same every time
        self.assertTrue(icons.biggest_png(ico)[1].startswith(b"\x89PNG"))

    def test_part_own_icon_is_used_and_others_get_a_tile(self):
        with temp_root() as tmp:
            root = Path(tmp)
            own, _ = icons.tile("Own", "own")
            write_part(root, "own", icon="own.ico")
            (root / "own" / "own.ico").write_bytes(own)
            write_part(root, "plain")
            ctx = make_ctx(root, FakeWorld(), root / "suite")
            made = icons.write_icons(ctx.parts, root / "data" / "icons")
            self.assertTrue(made["own"]["own"])
            self.assertFalse(made["plain"]["own"])
            self.assertEqual(Path(made["own"]["ico"]).read_bytes(), own)
            for name in ("suite", "own", "plain"):
                self.assertTrue(Path(made[name]["png"]).is_file())

    def test_a_damaged_own_icon_falls_back_to_a_tile(self):
        with temp_root() as tmp:
            root = Path(tmp)
            write_part(root, "own", icon="own.ico")
            (root / "own" / "own.ico").write_bytes(b"not an icon")
            ctx = make_ctx(root, FakeWorld(), root / "suite")
            made = icons.write_icons(ctx.parts, root / "icons")
            self.assertFalse(made["own"]["own"])


class NeedsTests(Base):
    def test_parts_rows_with_icons(self):
        code, out = run_cli(["parts", "--json", "--icons", str(self.root / "tmpicons")], self.world, self.root)
        self.assertEqual(code, 0)
        rows = {r["id"]: r for r in json.loads(out)["parts"]}
        self.assertTrue(Path(rows["jarvis"]["icon"]).is_file())
        self.assertEqual(rows["watch"]["needs_titles"], ["Hub"])
        self.assertFalse(rows["jarvis"]["installed"])

    def test_keys_are_joined_by_name_and_needed_parts_are_added(self):
        self.world.env["GUARD_CITY"] = "Mumbai"
        code, out = run_cli(["needs", "--parts", "jarvis,watch", "--json"], self.world, self.root)
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["parts"], ["jarvis", "hub", "watch"])
        self.assertEqual(data["added"], [{"id": "hub", "title": "Hub", "because": ["Watch"]}])
        keys_ = {k["env"]: k for k in data["keys"]}
        self.assertEqual(keys_["ANTHROPIC_API_KEY"]["parts"], ["Jarvis", "Hub"])
        self.assertEqual(keys_["ANTHROPIC_API_KEY"]["need"], "required")
        self.assertEqual(keys_["ANTHROPIC_API_KEY"]["name"], "Claude API key")
        self.assertEqual(keys_["TG_TOKEN"]["name"], "TG_TOKEN")
        inputs = {i["env"]: i for i in data["inputs"]}
        self.assertEqual(inputs["GUARD_CITY"]["value"], "Mumbai")
        self.assertEqual(inputs["GUARD_BRAVE_EXE"]["value"], "")
        self.assertFalse(data["pin"]["needed"])

    def test_a_saved_key_shows_as_saved_never_its_value(self):
        self.world.env["ANTHROPIC_API_KEY"] = FAKE_KEY
        code, out = run_cli(["needs", "--parts", "jarvis", "--json"], self.world, self.root)
        self.assertNotIn(FAKE_KEY, out)
        self.assertTrue(json.loads(out)["keys"][0]["saved"])


class SaveAndTestTests(Base):
    def test_test_key_reads_the_value_from_stdin_and_never_prints_it(self):
        self.world.http_handler = lambda m, u, b, h: HttpReply(200, b"{}")
        code, out = run_cli(["test-key", "ANTHROPIC_API_KEY", "--json"], self.world, self.root, FAKE_KEY + "\n")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["result"], "ok")
        self.assertNotIn(FAKE_KEY, out)
        self.assertEqual(self.world.requests[0]["headers"]["x-api-key"], FAKE_KEY)
        code, out = run_cli(["test-key", "NOBODY_KEY", "--json"], self.world, self.root, "x\n")
        self.assertEqual(code, 1)

    def test_save_keys_and_details(self):
        payload = {"keys": {"ANTHROPIC_API_KEY": FAKE_KEY, "TG_TOKEN": ""},
                   "inputs": {"GUARD_CITY": "Mumbai", "GUARD_BRAVE_EXE": "C:\\Apps\\Brave\\brave.exe"}}
        self.world.env["GUARD_CITY"] = "Delhi"
        code, out = run_cli(["save-keys", "--json"], self.world, self.root, json.dumps(payload) + "\n")
        self.assertEqual(code, 0, out)
        self.assertNotIn(FAKE_KEY, out)
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], FAKE_KEY)
        self.assertNotIn("TG_TOKEN", self.world.env)
        self.assertEqual(self.world.env["GUARD_CITY"], "Mumbai")
        saved = State(self.ctx().layout).read()[manage.SAVED]
        self.assertEqual(saved["ANTHROPIC_API_KEY"], {"had_before": False})
        self.assertEqual(saved["GUARD_CITY"], {"had_before": True})

    def test_one_wrong_value_saves_nothing(self):
        payload = {"keys": {"ANTHROPIC_API_KEY": FAKE_KEY}, "inputs": {"GUARD_CITY": "Pune",
                                                                       "GUARD_BRAVE_EXE": "brave.exe"}}
        code, out = run_cli(["save-keys", "--json"], self.world, self.root, json.dumps(payload) + "\n")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(set(data["problems"]), {"GUARD_CITY", "GUARD_BRAVE_EXE"})
        self.assertEqual(self.world.env, {})
        for bad in ("not json", json.dumps({"keys": {"NOBODY": "x"}}), json.dumps({"keys": ["x"]}),
                    json.dumps({"keys": {"ANTHROPIC_API_KEY": "a\u0007b"}})):
            code, out = run_cli(["save-keys", "--json"], self.world, self.root, bad + "\n")
            self.assertEqual(code, 1)
            self.assertEqual(self.world.env, {})

    def test_a_trial_saves_no_keys(self):
        State(self.ctx().layout).set_flag("trial", True)
        code, out = run_cli(["save-keys", "--json"], self.world, self.root,
                            json.dumps({"keys": {"ANTHROPIC_API_KEY": FAKE_KEY}}) + "\n")
        self.assertEqual(code, 1)
        self.assertEqual(self.world.env, {})


class InstallTests(Base):
    def test_install_reports_every_step_and_makes_shortcuts_and_the_settings_entry(self):
        code, out = self.install()
        self.assertEqual(code, 0, out)
        events = json_lines(out)
        plan = events[0]
        self.assertEqual(plan["event"], "plan")
        ids = [s["id"] for s in plan["steps"]]
        self.assertIn("task:jarvis", ids)
        self.assertNotIn("task:hub", ids)                    # only parts that ask for it start at sign-in
        self.assertEqual(ids[-3:], ["suite:icons", "suite:shortcuts", "suite:uninstall"])
        words = {s["id"]: s["words"] for s in plan["steps"]}
        self.assertEqual(words["venv:jarvis"], "Making its own folder")
        states = {}
        for e in events:
            if e["event"] == "step":
                states.setdefault(e["id"], []).append(e["state"])
        self.assertEqual(states["venv:jarvis"], ["running", "done"])
        self.assertEqual(states["suite:uninstall"], ["running", "done"])
        self.assertEqual(events[-1]["event"], "done")
        self.assertTrue(events[-1]["ok"])
        self.assertIn(f"{DESKTOP}\\Nova.lnk", self.world.shortcuts)
        self.assertIn(f"{PROGRAMS}\\Nova.lnk", self.world.shortcuts)
        app = self.world.shortcuts[f"{PROGRAMS}\\Nova apps\\Hub.lnk"]
        self.assertIn("open hub", app["arguments"])
        self.assertTrue(app["icon"].endswith("hub.ico"))
        self.assertTrue(app["target"].endswith("pythonw.exe"))
        entry = self.world.uninstall["Suite"]
        self.assertEqual(entry["DisplayName"], "Nova")
        self.assertIn("-Uninstall", entry["UninstallString"])
        self.assertTrue(Path(entry["DisplayIcon"]).is_file())
        st = State(self.ctx().layout).read()
        self.assertEqual(st["selected"], ["jarvis", "hub", "watch"])
        self.assertEqual(len(st["shortcuts"]), 2)

    def test_adding_apps_keeps_the_ones_installed(self):
        self.install("jarvis", shortcuts=False)
        code, out = self.install("hub", shortcuts=False)
        self.assertEqual(code, 0, out)
        self.assertEqual(State(self.ctx().layout).read()["selected"], ["jarvis", "hub"])

    def test_a_failed_part_says_so_and_the_others_go_on(self):
        def hook(argv, cwd, inp):
            if "pip" in argv and "hub" in " ".join(argv):
                from suite.world import Ran
                return Ran(1, "no network")
            return self.make_venv(argv, cwd, inp)
        self.world.run_hook = hook
        code, out = self.install("jarvis,hub", shortcuts=False)
        self.assertEqual(code, 1)
        events = json_lines(out)
        done = events[-1]
        self.assertEqual(done["results"]["jarvis"], "ok")
        self.assertNotEqual(done["results"]["hub"], "ok")
        failed = [e for e in events if e["event"] == "step" and e["state"] == "failed"]
        self.assertEqual(failed[0]["part"], "hub")
        self.assertTrue(failed[0]["why"])

    def test_a_trial_folder_refuses_the_window_install(self):
        State(self.ctx().layout).set_flag("trial", True)
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["event"], "done")
        self.assertEqual(self.world.shortcuts, {})


class DashboardTests(Base):
    def test_cards_todo_and_buttons(self):
        self.install("jarvis,hub", shortcuts=False)
        self.world.mutexes.add("Local\\J")
        code, out = run_cli(["dashboard", "--json"], self.world, self.root)
        self.assertEqual(code, 0)
        data = json.loads(out)
        cards = {c["id"]: c for c in data["cards"]}
        self.assertEqual(cards["jarvis"]["status"], "Running")
        self.assertTrue(cards["jarvis"]["can_stop"])
        self.assertEqual(cards["hub"]["status"], "Needs attention")
        self.assertIn("Your city", cards["hub"]["why"])      # a required detail is missing, named in plain words
        self.assertIn("Your city", cards["hub"]["action"])   # and it is what the card asks for
        self.assertEqual(cards["jarvis"]["action"], "")
        self.assertIsNone(data["usage"])                     # no invite: nothing is sent, so there is no switch for it
        self.assertEqual(cards["watch"]["status"], "Not installed")
        self.assertTrue(data["can_add_apps"])
        todo = {t["id"]: t for t in data["todo"]}
        self.assertFalse(todo["voice"]["done"])
        (self.root / "jarvis" / "data").mkdir()
        (self.root / "jarvis" / "data" / "voiceprint.npz").write_bytes(b"x")
        code, out = run_cli(["dashboard", "--json", "--quick"], self.world, self.root)
        self.assertTrue({t["id"]: t for t in json.loads(out)["todo"]}["voice"]["done"])

    def test_missing_key_is_named(self):
        self.install("jarvis", shortcuts=False)
        data = json.loads(run_cli(["dashboard", "--json"], self.world, self.root)[1])
        card = {c["id"]: c for c in data["cards"]}["jarvis"]
        self.assertEqual(card["status"], "Needs attention")
        self.assertIn("Claude API key", card["why"])
        self.assertEqual(card["action"], "Add: Claude API key")

    @mock.patch.dict(contract.WITHOUT_KEYS, clear=True)              # the sample app has Jarvis's id
    def test_an_app_that_is_of_use_without_its_key_starts_and_its_card_says_so(self):
        """A friend who skipped the Claude key can start Jarvis (25 Dec 2026); every other app still refuses."""
        self.install("jarvis", shortcuts=False)
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\J")
        part = self.ctx().part("jarvis")
        ok, words = status.start_part(self.ctx(), part)
        self.assertFalse(ok)                                    # the field is not there: refused, as before
        self.assertIn("Claude API key", words)
        self.assertEqual(self.world.spawned, [])
        path = self.root / "jarvis" / "suite.json"
        says = "Without a Claude key, it only does simple orders."
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "without_keys": says}), encoding="utf-8")
        code, out = run_cli(["start-apps", "--parts", "jarvis", "--json"], self.world, self.root)
        self.assertTrue(json.loads(out)["ok"], out)
        data = json.loads(run_cli(["dashboard", "--json"], self.world, self.root)[1])
        card = {c["id"]: c for c in data["cards"]}["jarvis"]
        self.assertEqual((card["status"], card["why"]), ("Running", says + " Add it with Change keys."))
        self.assertIn("NOT YET", [c["status"] for c in data["checks"] if c["id"] == "key:ANTHROPIC_API_KEY"])
        self.world.env["ANTHROPIC_API_KEY"] = FAKE_KEY
        data = json.loads(run_cli(["dashboard", "--json"], self.world, self.root)[1])
        self.assertTrue({c["id"]: c for c in data["cards"]}["jarvis"]["why"].startswith("Running now."))

    def test_a_missing_detail_still_stops_an_app_that_is_of_use_without_its_key(self):
        path = self.root / "hub" / "suite.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "without_keys": "x"}), encoding="utf-8")
        self.install("hub", shortcuts=False)
        ok, words = status.start_part(self.ctx(), self.ctx().part("hub"))
        self.assertFalse(ok)
        self.assertIn("Your city", words)

    def test_a_step_that_is_open_is_the_action_but_never_a_step_of_jarvis(self):
        part = SimpleNamespace(id="mail", keys=(), inputs=())
        todo = [{"part": "mail", "label": "Sign in to Outlook", "done": False}, {"part": "jarvis", "label": "Voice", "done": False}]
        self.assertEqual(manage._action(part, [], todo), "Sign in to Outlook")
        todo[0]["done"] = True
        self.assertEqual(manage._action(part, [], todo), "")
        self.assertEqual(manage._action(SimpleNamespace(id="jarvis", keys=(), inputs=()), [], todo), "")

    def test_todo_runs_in_the_part_venv_and_is_ticked(self):
        self.install("jarvis,hub", shortcuts=False)
        code, out = run_cli(["todo", "hub", "google"], self.world, self.root)
        self.assertEqual(code, 0, out)
        argv = self.world.live[-1]
        self.assertTrue(argv[0].endswith("python.exe"))
        self.assertIn("venvs", argv[0])
        data = json.loads(run_cli(["dashboard", "--json", "--quick"], self.world, self.root)[1])
        self.assertTrue({t["id"]: t for t in data["todo"]}["google"]["done"])
        self.world.live_code = 1
        self.assertEqual(run_cli(["todo", "jarvis", "voice"], self.world, self.root)[0], 1)
        self.assertEqual(run_cli(["todo", "watch", "x"], self.world, self.root)[0], 1)

    def test_todo_with_stop_first_stops_and_starts_the_app(self):
        self.install("jarvis", shortcuts=False)
        self.world.mutexes.add("Local\\J")
        self.world.event_ok = False                          # nobody takes the stop event: its own programs end
        self.world.on_end = lambda w, v: w.mutexes.discard("Local\\J")
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\J")
        self.world.env["ANTHROPIC_API_KEY"] = FAKE_KEY
        self.world.on_live = lambda w, argv, cwd: (Path(cwd) / "data").mkdir(exist_ok=True) or \
            (Path(cwd) / "data" / "voiceprint.npz").write_bytes(b"x")
        code, out = run_cli(["todo", "jarvis", "voice"], self.world, self.root)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.world.spawned)                  # started again after the voice setup

    def test_a_step_goes_on_when_the_window_that_reads_it_is_closed(self):
        self.install("jarvis", shortcuts=False)
        self.world.mutexes.add("Local\\J")
        self.world.event_ok = False
        self.world.on_end = lambda w, v: w.mutexes.discard("Local\\J")
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\J")
        self.world.env["ANTHROPIC_API_KEY"] = FAKE_KEY

        def nobody_reads(words):
            raise OSError(22, "Invalid argument")
        manage.run_todo(self.ctx(), "jarvis", "voice", nobody_reads)
        self.assertEqual(self.world.live[-1][1:], ["-m", "enroll"])      # the step was opened
        self.assertIn("Local\\J", self.world.mutexes)                    # and Jarvis runs again

    def test_todo_with_a_done_file_is_not_done_on_exit_code_alone(self):
        # Sandbox, 10 Dec 2026: wake training closed at once with exit 0 and the To do list said Done.
        self.install("jarvis", shortcuts=False)
        self.world.live_code = 0                             # the program ended "well" but wrote nothing
        code, out = run_cli(["todo", "jarvis", "voice"], self.world, self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("did not finish", out)
        data = json.loads(run_cli(["dashboard", "--json", "--quick"], self.world, self.root)[1])
        self.assertFalse({t["id"]: t for t in data["todo"]}["voice"]["done"])

    def test_open_starts_and_opens_the_page(self):
        self.install("hub", shortcuts=False)
        self.world.env["GUARD_CITY"] = "Delhi"
        self.world.on_spawn = lambda w, argv: w.ports.add(8781)
        code, out = run_cli(["open", "hub"], self.world, self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.world.pages_opened, ["http://127.0.0.1:8781/"])


class ShortcutTests(Base):
    def test_shortcuts_follow_what_is_installed(self):
        self.install("jarvis,hub", shortcuts=False)
        code, out = run_cli(["shortcuts", "--desktop", DESKTOP, "--programs", PROGRAMS, "--json"], self.world,
                            self.root)
        self.assertEqual(code, 0, out)
        self.assertIn(f"{PROGRAMS}\\Nova apps\\Jarvis.lnk", self.world.shortcuts)
        st = State(self.ctx().layout)
        data = st.read()
        data["selected"] = ["jarvis"]
        st.save(data)
        run_cli(["shortcuts", "--desktop", DESKTOP, "--programs", PROGRAMS], self.world, self.root)
        self.assertIn(f"{PROGRAMS}\\Nova apps\\Hub.lnk", self.world.deleted)
        self.assertEqual(list(st.read()["app_shortcuts"]), ["jarvis"])

    def _old_suite_install(self):
        """An install made before the rename: a recorded "Suite" shortcut on the Desktop and in the Start menu, and an
        app shortcut in the old "Suite apps" folder."""
        self.install("jarvis", shortcuts=False)
        st = State(self.ctx().layout)
        old = [f"{DESKTOP}\\Suite.lnk", f"{PROGRAMS}\\Suite.lnk"]
        st.set_flag("shortcuts", old)
        st.set_flag("app_shortcuts", {"jarvis": f"{PROGRAMS}\\Suite apps\\Jarvis.lnk"})
        return st, old

    def test_the_shortcut_is_named_nova(self):
        self.install("jarvis", shortcuts=False)
        run_cli(["shortcuts", "--desktop", DESKTOP, "--programs", PROGRAMS], self.world, self.root)
        self.assertIn(f"{DESKTOP}\\Nova.lnk", self.world.shortcuts)
        self.assertIn(f"{PROGRAMS}\\Nova.lnk", self.world.shortcuts)
        self.assertNotIn(f"{DESKTOP}\\Suite.lnk", self.world.shortcuts)

    def test_an_upgrade_removes_the_old_suite_shortcuts_it_made(self):
        st, old = self._old_suite_install()
        run_cli(["shortcuts", "--desktop", DESKTOP, "--programs", PROGRAMS], self.world, self.root)
        for lnk in old:
            self.assertIn(lnk, self.world.deleted)
        self.assertIn(f"{PROGRAMS}\\Suite apps\\Jarvis.lnk", self.world.deleted)
        self.assertIn(f"{PROGRAMS}\\Nova apps\\Jarvis.lnk", self.world.shortcuts)
        got = st.read()
        self.assertEqual(got["app_shortcuts"], {"jarvis": f"{PROGRAMS}\\Nova apps\\Jarvis.lnk"})
        self.assertFalse([p for p in got["shortcuts"] if "Suite" in p])
        self.assertIn(f"{DESKTOP}\\Nova.lnk", got["shortcuts"])

    def test_a_suite_shortcut_this_installer_did_not_make_is_left_alone(self):
        self.install("jarvis", shortcuts=False)
        self.world.shortcuts[f"{DESKTOP}\\Suite.lnk"] = {"target": "notepad.exe"}     # someone else's, not recorded
        run_cli(["shortcuts", "--desktop", DESKTOP, "--programs", PROGRAMS], self.world, self.root)
        self.assertIn(f"{DESKTOP}\\Suite.lnk", self.world.shortcuts)
        self.assertNotIn(f"{DESKTOP}\\Suite.lnk", self.world.deleted)
        self.assertNotIn(f"{PROGRAMS}\\Suite.lnk", self.world.deleted)

    def test_the_settings_entry_shows_nova_under_the_old_key(self):
        self.install("jarvis")
        entry = self.world.uninstall["Suite"]
        self.assertEqual(entry["DisplayName"], "Nova")
        self.assertEqual(entry["Publisher"], "Nova")

    def test_remove_all_still_takes_the_old_named_shortcuts(self):
        st, old = self._old_suite_install()
        with mock.patch.object(manage, "safe_cleanup_folder", lambda folder: True):
            code, out = run_cli(["remove-all", "--json"], self.world, self.root)
        self.assertIn(f"{PROGRAMS}\\Suite apps\\Jarvis.lnk", self.world.deleted)

    def test_register_uninstall_refuses_a_trial(self):
        State(self.ctx().layout).set_flag("trial", True)
        code, out = run_cli(["register-uninstall", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertEqual(self.world.uninstall, {})


class RemoveTests(Base):
    def setUp(self):
        super().setUp()
        self.world.env["OWN_KEY"] = "was-here-before"
        self.world.env["GUARD_CITY"] = "Pune"
        self.install()
        payload = {"keys": {"ANTHROPIC_API_KEY": FAKE_KEY, "TG_TOKEN": FAKE_TG}, "inputs": {"GUARD_CITY": "Delhi"}}
        run_cli(["save-keys", "--json"], self.world, self.root, json.dumps(payload) + "\n")

    def test_a_part_another_needs_is_refused(self):
        code, out = run_cli(["remove", "hub", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("Watch needs Hub", json.loads(out)["words"])
        self.assertTrue((self.root / "hub").is_dir())

    def test_plan_then_remove_one_app(self):
        code, out = run_cli(["remove", "jarvis", "--plan", "--json"], self.world, self.root)
        plan = json.loads(out)
        self.assertEqual(plan["keys_removed"], ["TG_TOKEN"])             # Hub still uses the Claude key
        self.assertEqual(plan["keys_kept"][0]["env"], "ANTHROPIC_API_KEY")
        self.assertIn("Hub", plan["keys_kept"][0]["why"])
        self.assertEqual(plan["task"], "Suite - jarvis")
        self.assertTrue(plan["folder"].endswith("jarvis"))
        self.assertNotIn(FAKE_KEY, out)
        self.assertTrue((self.root / "jarvis").is_dir())               # a plan changes nothing
        code, out = run_cli(["remove", "jarvis", "--json"], self.world, self.root)
        self.assertEqual(code, 0, out)
        self.assertFalse((self.root / "jarvis").exists())
        self.assertFalse(self.ctx().layout.venv("jarvis").exists())
        self.assertNotIn("Suite - jarvis", self.world.tasks)
        self.assertNotIn("TG_TOKEN", self.world.env)
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], FAKE_KEY)
        self.assertIn(f"{PROGRAMS}\\Nova apps\\Jarvis.lnk", self.world.deleted)
        st = State(self.ctx().layout).read()
        self.assertEqual(st["selected"], ["hub", "watch"])
        self.assertNotIn("jarvis", st["parts"])
        self.assertTrue((self.root / "hub").is_dir())

    def test_a_running_app_that_will_not_stop_is_kept(self):
        self.world.mutexes.add("Local\\J")
        self.world.end_ok = False
        code, out = run_cli(["remove", "jarvis", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertTrue((self.root / "jarvis").is_dir())

    def test_a_task_windows_keeps_stops_the_removal(self):
        self.world.task_remove = lambda name: False
        code, out = run_cli(["remove", "jarvis", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("Task Scheduler", json.loads(out)["words"])
        self.assertTrue((self.root / "jarvis").is_dir())

    def test_remove_all(self):
        (self.root / "data" / "install.json").exists() or self.fail("no install.json")
        # The plan only reports. Whether the folder may go is safe_cleanup_folder's answer: fixed both ways here,
        # since the test folder is a real Windows path on the PC and none on Linux (14 Dec 2026, J218 step 2).
        with mock.patch.object(manage, "safe_cleanup_folder", lambda folder: False):
            code, out = run_cli(["remove-all", "--plan", "--json"], self.world, self.root)
        plan = json.loads(out)
        self.assertEqual(sorted(plan["keys_removed"]), ["ANTHROPIC_API_KEY", "TG_TOKEN"])
        self.assertTrue(plan["settings_entry"])
        self.assertFalse(plan["folder_deleted"])
        with mock.patch.object(manage, "safe_cleanup_folder", lambda folder: True):
            code, out = run_cli(["remove-all", "--plan", "--json"], self.world, self.root)
        self.assertTrue(json.loads(out)["folder_deleted"])
        self.assertEqual(self.world.later, [])                          # a plan deletes nothing
        with mock.patch.object(manage, "safe_cleanup_folder", lambda folder: True):
            code, out = run_cli(["remove-all", "--json"], self.world, self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.world.tasks, {})
        self.assertNotIn("Suite", self.world.uninstall)
        self.assertNotIn("ANTHROPIC_API_KEY", self.world.env)
        self.assertEqual(self.world.env["GUARD_CITY"], "Delhi")         # it was on the PC before: left alone
        self.assertEqual(self.world.env["OWN_KEY"], "was-here-before")
        self.assertEqual(self.world.later, [str(self.root)])
        for lnk in (f"{DESKTOP}\\Nova.lnk", f"{PROGRAMS}\\Nova.lnk", f"{PROGRAMS}\\Nova apps\\Hub.lnk"):
            self.assertIn(lnk, [str(Path(d)) for d in self.world.deleted] + self.world.deleted)

    def test_remove_without_a_part_is_the_old_command(self):
        code, out = run_cli(["remove"], self.world, self.root)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "jarvis").is_dir())               # files and keys stay
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], FAKE_KEY)

    def test_a_trial_refuses_remove_all(self):
        State(self.ctx().layout).set_flag("trial", True)
        code, out = run_cli(["remove-all", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertEqual(self.world.later, [])


class AnswerFileTests(Base):
    def test_answer_file_gets_every_line_and_stdout_nothing(self):
        path = self.root / "data" / "answer.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        code, out = run_cli(["--answer-file", str(path), "install", "--parts", "jarvis", "--progress-json"],
                            self.world, self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        events = json_lines(path.read_text(encoding="utf-8"))
        self.assertEqual(events[0]["event"], "plan")
        self.assertEqual(events[-1]["event"], "done")

    def test_a_crash_still_ends_with_a_done_line(self):
        path = self.root / "answer.jsonl"
        with mock.patch.object(manage, "install", side_effect=RuntimeError("boom")):
            code, _ = run_cli(["--answer-file", str(path), "install", "--parts", "jarvis", "--progress-json"],
                              self.world, self.root)
        self.assertEqual(code, 2)
        last = json_lines(path.read_text(encoding="utf-8"))[-1]
        self.assertEqual((last["event"], last["ok"]), ("done", False))
        self.assertIn("boom", last["words"])

    def test_needs_says_why_windows_asks_for_permission(self):
        _, out = run_cli(["needs", "--parts", "jarvis", "--json"], self.world, self.root)
        self.assertIn("Jarvis starts when you sign in", json.loads(out)["admin"])
        _, out = run_cli(["needs", "--parts", "hub", "--json"], self.world, self.root)
        self.assertEqual(json.loads(out)["admin"], "")


def window_text(name="SuiteApp.ps1"):
    return (ROOT / "suite" / name).read_text(encoding="ascii")


class NewcomerTests(unittest.TestCase):
    """A person who never heard of Nova, Python or an API key can finish the install (25 Dec 2026)."""

    def play(self, script, functions, timeout=90):
        """The scripts' own functions in a real PowerShell, with stand-ins around them. No window is shown."""
        shell = os.environ.get("NOVA_PWSH") or shutil.which("powershell")
        if not shell:
            self.skipTest("no PowerShell on this PC")
        load = """
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
function Load-From($file, $names) {
    $tree = [System.Management.Automation.Language.Parser]::ParseFile($file, [ref]$null, [ref]$null)
    foreach ($f in $tree.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
        if ($names -contains $f.Name) { $f.Extent.Text -replace "^function ", "function global:" }
    }
}
"""
        for file, names in functions.items():
            listed = ", ".join(f'"{n}"' for n in names)
            load += f"foreach ($t in @(Load-From '{ROOT / 'suite' / file}' @({listed}))) {{ . ([scriptblock]::Create($t)) }}\n"
        with temp_root() as tmp:
            path = Path(tmp) / "play.ps1"
            path.write_text(load + script, encoding="utf-8-sig")
            done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
                                  capture_output=True, timeout=timeout, check=False)
        self.assertEqual(done.returncode, 0, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def test_the_pin_box_knows_a_pin_as_the_installer_does(self):
        typed = ["ABCD-2345", "abcd2345", " ab cd-23 45 ", "ABCD\u20132345", "ABCD\u200b2345\ufeff", "ABCD-234", "ABCD-23456",
                 "ABCD-2340", "ABCD-234O", "ABCD_2345", "", "hello", "sk-ant-made-up"]
        got = self.play(f"$t = ConvertFrom-Json '{json.dumps(typed)}'\n"
                        "ConvertTo-Json @($t | ForEach-Object { [bool](Pin-Look $_).ok })", {"SuiteApp.ps1": ["Pin-Look"]})
        self.assertEqual(got, [friend.normalize_pin(t) is not None for t in typed])
        self.assertIn(True, got)
        self.assertIn(False, got)

    def test_a_text_that_is_no_claude_key_is_said_at_once_and_sent_nowhere(self):
        got = self.play("""
function Brush($hex) { return $hex }
function Check-Ready { }
$script:sent = 0; $script:where = "pack"
function Start-Call { $script:sent += 1 }
$out = @()
foreach ($text in @("ABCD-2345", "https://console.anthropic.com/settings/keys", "SK-ANT-MADEUP", "sk-ant-made up", " sk-ant-made-up ")) {
    $script:sent = 0
    $row = @{ env = "K"; test = "anthropic"; box = @{ Password = $text }; result = @{ Text = ""; Foreground = "" }; state = ""; turn = 1; asked = -1 }
    Test-Key $row
    $out += @{ sent = $script:sent; state = $row.state; words = $row.result.Text }
}
ConvertTo-Json @($out)
""", {"SuiteApp.ps1": ["Test-Key"]})
        self.assertEqual([(g["sent"], g["state"]) for g in got], [(0, "bad")] * 4 + [(1, "testing")])
        for g in got[:4]:
            self.assertIn("starts with sk-ant-", g["words"])
            self.assertIn("Nothing was sent", g["words"])

    def test_an_old_answer_never_speaks_for_a_changed_key(self):
        text = window_text()
        self.assertIn("$r.turn += 1", text)
        self.assertIn("$row.asked = $row.turn", text)
        self.assertRegex(text, r"\$script:onTested = \{\s+param\(\$text, \$code, \$row\)\s+if \(\$row\.asked -ne \$row\.turn\) \{ return \}")

    def test_the_helper_program_is_one_button_and_only_a_press_installs_it(self):
        got = self.play("""
Add-Type -AssemblyName PresentationFramework
$script:ran = @()
function global:Start-Process { param($FilePath, $WindowStyle, [switch]$PassThru, $ArgumentList)
    $script:ran += ($FilePath + " " + $WindowStyle + " " + ($ArgumentList -join " ")); return @{ Handle = 1; HasExited = $false; ExitCode = 0 } }
$w = New-HelperWindow ""
$w.Close()
$closed = @{ asked = $script:helper.asked; ran = $script:ran.Count }
$w = New-HelperWindow "more"
$words = $w.FindName("Words").Text
$w.FindName("Go").RaiseEvent((New-Object System.Windows.RoutedEventArgs([System.Windows.Controls.Button]::ClickEvent)))
$out = @{ closed = $closed; words = $words; asked = $script:helper.asked; ran = @($script:ran); go = [string]$w.FindName("Go").Visibility
          bar = [string]$w.FindName("Bar").Visibility; ticking = $script:helper.timer.IsEnabled }
$w.Close()
ConvertTo-Json $out -Depth 4
""", {"Install-Suite.ps1": ["New-HelperWindow"]})
        self.assertEqual(got["closed"], {"asked": False, "ran": 0})
        self.assertTrue(got["asked"] and got["ticking"])
        self.assertEqual((got["go"], got["bar"], len(got["ran"])), ("Collapsed", "Visible", 1))
        self.assertIn("winget.exe Hidden install -e --id Python.Python.3.12 --architecture x64 --scope user", got["ran"][0])
        for word in ("winget", "3.12", "administrator"):
            self.assertNotIn(word, got["words"])

    def test_a_winget_that_hangs_is_ended_after_ten_minutes(self):
        got = self.play("""
function Run-Program($file, $a) { $script:did += @($file + " " + ($a -join " ")) }
function Start-SecondTry($h, $why) { $script:did += @("second" + $why) }
$out = @()
foreach ($case in @(@(9, $false), @(11, $false), @(11, $true))) {
    $script:did = @()
    Watch-Helper @{ run = @{ HasExited = $false; Id = 77 }; since = (Get-Date).AddMinutes(-$case[0]); second = $case[1]
                    timer = (New-Object System.Timers.Timer); said = "" }
    $out += ($script:did -join "; ")
}
ConvertTo-Json @($out)
""", {"Install-Suite.ps1": ["Watch-Helper"]})
        self.assertEqual(got, ["", "taskkill.exe /PID 77 /T /F; second Windows' installer was not done after 10 minutes, "
                                   "so it was ended.", ""])

    def test_a_damaged_nova_is_closed_before_the_new_installer_starts(self):
        got = self.play('ConvertTo-Json @((End-Info "NOVA-19").next, (End-Info "NOVA-36").next)', {"InstallLog.ps1": ["End-Info"]})
        for words in got:
            self.assertRegex(words, r"[Cc]lose Nova, then download it again .*start the new installer")

    def test_closing_nova_asks_first_while_a_step_is_open(self):
        text = window_text()
        self.assertIn("if ($script:busy -or $script:todoBusy) {", text[text.index("$window.Add_Closing({"):])

    def test_the_installer_without_python_from_start_to_end(self):
        """The whole script with -Window on a PC without Python: the small window (off screen here), its press, its end."""
        shell = shutil.which("powershell")
        if not shell:
            self.skipTest("no Windows PowerShell on this PC")

        def changed(text, pairs):
            for old, new in pairs:
                self.assertEqual(text.count(old), 1, old)
                text = text.replace(old, new)
            return text

        script = changed(window_text("Install-Suite.ps1"), (
            ("function Find-Python {", 'function Find-Python {\n    return ""'),
            ('WindowStartupLocation="CenterScreen"',
             'WindowStartupLocation="Manual" Left="-9000" Top="-9000" ShowInTaskbar="False" ShowActivated="False"'),
            ('-FilePath "winget.exe"', '-FilePath "cmd.exe"'),
            ('@("install", "-e", "--id",', '@("/c", $env:NOVA_TEST_WINGET,'),
            ("function Save-Web($url, $file) {",
             'function Save-Web($url, $file) {\n    [IO.File]::WriteAllText($file, "not a program"); return'),
            ("    return $small\n", """    $small.Add_ContentRendered({
        $go = $script:helper.window.FindName("Go")
        if (-not $env:NOVA_TEST_PRESS) { $script:helper.window.Close(); return }
        $go.RaiseEvent((New-Object System.Windows.RoutedEventArgs([System.Windows.Controls.Button]::ClickEvent)))
        if ($env:NOVA_TEST_PRESS -eq "close") { $script:helper.window.Close() }
    })
    return $small
""")))
        log_script = changed(window_text("InstallLog.ps1"), (
            ('function Tell-Person($text, $title = "Nova") {',
             'function Tell-Person($text, $title = "Nova") {\n    Write-Log ("BOX: " + $text); return'),))
        for press, code, winget in (("1", 1, "exit 5"), ("", 0, "exit 5"), ("close", 1, "ping -n 6 127.0.0.1 >nul & rem")):
            with temp_root() as tmp:
                suite = Path(tmp) / "pack" / "suite"
                suite.mkdir(parents=True)
                for name in ("nova.ico", "__main__.py"):
                    shutil.copy(ROOT / "suite" / name, suite / name)
                (suite / "Install-Suite.ps1").write_text(script, encoding="ascii")
                (suite / "InstallLog.ps1").write_text(log_script, encoding="ascii")
                done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                       str(suite / "Install-Suite.ps1"), "-Window", "-Target", str(Path(tmp) / "to")],
                                      capture_output=True, text=True, timeout=60, check=False,
                                      env=dict(os.environ, TEMP=tmp, TMP=tmp, LOCALAPPDATA=tmp, NOVA_TEST_PRESS=press, NOVA_TEST_WINGET=winget))
                log = "".join(p.read_text(encoding="utf-8", errors="replace") for p in Path(tmp).rglob("*log*.txt"))
                self.assertFalse((Path(tmp) / "to" / "suite").exists())
            self.assertEqual(done.returncode, code, done.stdout + done.stderr + log)
            if press == "close":                    # the hidden installer goes on: not a failure
                self.assertIn("BOX: Python is still being installed. Start the Nova installer again in a few minutes.", log)
                self.assertNotIn("could not be installed", log)
            elif press:
                self.assertIn("BOX: The helper program (Python) could not be installed.", log)
                self.assertIn("code 5", log)
                self.assertIn("Trying python.org", log)
                self.assertIn("The download was not started", log)      # nobody signed the stand-in
                self.assertIn("not the real one, so it was not used", log)
                self.assertIn("start the Nova installer again", log)
            else:
                self.assertNotIn("BOX", log)
                self.assertIn("Nothing was installed", log)

    def test_the_second_try_runs_only_what_the_python_foundation_signed(self):
        got = self.play("""
function Write-Log($t) { }
$script:PythonUrl = "https://example.invalid/python.exe"
$env:TEMP = Join-Path $PSScriptRoot "temp"
function Save-Web($url, $file) { if ($script:offline) { throw "no internet" }; [IO.File]::WriteAllText($file, "x") }
function Run-Program($file, $a) { $script:ran += @(($a -join " ")); return @{ code = 0; err = "" } }
function Get-AuthenticodeSignature($LiteralPath) {
    if ($script:who -eq "") { return @{ Status = "NotSigned"; SignerCertificate = $null } }
    $c = New-Object PSObject
    $c | Add-Member ScriptMethod GetNameInfo { param($kind, $issuer) return $script:who }
    return @{ Status = $script:state; SignerCertificate = $c }
}
$out = @()
foreach ($case in @(@("Valid", "Python Software Foundation"), @("Valid", "Python Software Foundation Ltd"), @("Valid", "python software foundation"),
                    @("HashMismatch", "Python Software Foundation"), @("NotTrusted", "Python Software Foundation"), @("Valid", ""),
                    @("offline", "Python Software Foundation"))) {
    $script:state = $case[0]; $script:who = $case[1]; $script:ran = @(); $script:offline = ($case[0] -eq "offline")
    $code = Install-FromWeb
    $out += @{ code = $code; ran = @($script:ran); left = @(Get-ChildItem (Join-Path $env:TEMP "Nova")).Count }
}
ConvertTo-Json @($out) -Depth 4
""", {"Install-Suite.ps1": ["Install-FromWeb", "Signer-Of"]})
        self.assertEqual([g["code"] for g in got], [0, 42, 42, 42, 42, 42, 41])
        self.assertEqual(got[0]["ran"], ["/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0 Include_doc=0 Include_dev=0"])
        self.assertEqual([len(g["ran"]) for g in got[1:]], [0] * 6)
        self.assertEqual([g["left"] for g in got], [0] * 7)                 # its folder is gone each time
        text = window_text("Install-Suite.ps1")
        self.assertIn('"https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"', text)
        self.assertIn("SecurityProtocolType]::Tls12", text)

    def test_the_first_stop_is_calm_and_the_second_one_says_more(self):
        got = self.play("""
Add-Type -AssemblyName PresentationFramework
function Write-Log($t) { $script:log += $t }
function Hide-Private($t) { return $t }
function Free-MB($p) { return 90000 }
function Say-Msg($t, $bad) { $script:said = $t }
function Clear-EndBoxOnly { $uiInstallRows.Children.Clear() }
function New-Text($t, $size, $color) { $b = New-Object System.Windows.Controls.TextBlock; $b.Text = $t; return $b }
function New-Sign($s, $size, $color) { return (New-Text "" 1 "") }
function New-Button($t, $click, $tag) { $b = New-Object System.Windows.Controls.Button; $b.Content = $t; return $b }
function New-Card($icon, $w) {
    $c = @{ border = (New-Object System.Windows.Controls.Border); body = (New-Object System.Windows.Controls.StackPanel); icon = (New-Object System.Windows.Controls.StackPanel) }
    $c.border.Child = $c.body; return $c
}
foreach ($n in "uiNextPanel", "uiStartBox", "uiInstallAll", "uiInstallRows") { Set-Variable $n (New-Object System.Windows.Controls.StackPanel) }
$uiDoneBtn = New-Object System.Windows.Controls.Button
$uiInstallTitle = New-Text "" 1 ""; $uiInstallText = New-Text "" 1 ""
$script:stops = 0; $script:lastStep = ""; $Root = "C:"
$out = @()
foreach ($end in @(@("NOVA-16", (End-Info "NOVA-16").what), @("NOVA-15", "pip said: no space"), @("NOVA-14", "x"))) {
    if ($end[0] -eq "NOVA-15") { $script:stops = 0 }
    foreach ($time in 1, 2) {
        $script:log = ""
        Show-Ending $end[0] $end[1] 1
        $body = $uiInstallRows.Children[0].Child
        $out += @{ title = $uiInstallTitle.Text; words = (@($body.Children | Where-Object { $_.Text } | ForEach-Object { $_.Text }) -join " | ")
                   buttons = @(@($body.Children | Where-Object { $_.Children })[0].Children | ForEach-Object { $_.Content }); said = $script:said; log = $script:log }
    }
}
ConvertTo-Json @($out) -Depth 4
""", {"SuiteApp.ps1": ["Show-Ending"], "InstallLog.ps1": ["End-Info"]})
        closed, closed2, failed, failed2, other, _ = got
        for g in (closed, closed2, failed, failed2):
            self.assertEqual(g["title"], "It stopped halfway. Nothing is lost.")
            self.assertNotIn("..", g["said"])
            self.assertIn("Try again", g["buttons"])
            self.assertIn("Open the log", g["buttons"])
        for g in (closed, failed):
            self.assertNotIn("antivirus", g["words"])
            self.assertNotIn("Copy the details", g["buttons"])
        self.assertIn("antivirus", closed["log"])                           # the log has all of it from the first time
        self.assertIn("pip said: no space", failed["words"])                # a real reason is never held back
        self.assertIn("antivirus history", closed2["words"])
        for g in (closed2, failed2, other):
            self.assertIn("Copy the details", g["buttons"])
        self.assertIn("send them to the person who gave you Nova", failed2["words"])

    def test_how_much_it_downloads_is_said_only_when_known(self):
        got = self.play("""
$script:needs = @{ options = @(@{ id = "jarvis.backup_brain"; size_mb = 3000; installed = $false }, @{ id = "jarvis.control_mode"; size_mb = 0; installed = $false }) }
$out = @()
foreach ($case in @(@("jarvis", ""), @("jarvis", "jarvis.backup_brain"), @("second-brain", ""))) { $script:optIds = @($case[1]); $out += (Download-Words @($case[0])) }
ConvertTo-Json @($out)
""", {"SuiteApp.ps1": ["Download-Words"]})
        self.assertEqual(got, [" It downloads more than 1 GB.", " It downloads more than 4 GB.", ""])

    def test_the_price_on_the_key_page_is_the_one_price(self):
        about = next(o["about"] for o in json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))["options"] if o["id"] == "control_mode")
        price = about[about.index("About 60 rupees"):]
        self.assertIn("\u20b960 a month at 20 commands a day", control_start.COST)
        self.assertIn("How much? " + price, window_text())

    def test_what_nova_sends_keeps_every_fact(self):
        whole = " ".join(friend.NOTICE)
        for fact in ("hour", "3 days", "counts"):
            self.assertIn(fact, whole)
        self.assertNotIn("python -m", whole)
        text = window_text()
        self.assertRegex(text, r'Expander x:Name="PinDetails"[^>]*>\s*<TextBlock x:Name="PinNotice"')
        for name in ("UsageSeeBtn", "UsageBtn"):
            self.assertIn(f"$ui{name}.Add_Click", text)

    def test_jarvis_comes_first_and_his_steps_are_not_called_first(self):
        ctx = SimpleNamespace(parts=[SimpleNamespace(id=i, title=i) for i in ("second-brain", "equity-intelligence", "jarvis")])
        with mock.patch.object(manage, "_shown_order", lambda c, installed=(): sorted(c.parts, key=lambda p: p.id != "jarvis")):
            self.assertEqual(manage._in_order(ctx, ["second-brain", "jarvis"]), ["jarvis", "second-brain"])
        text = window_text()
        self.assertIn('Where-Object { $_ -and $_.part -ne "jarvis" }', text)
        self.assertIn('Jarvis is ready: say "Hey Jarvis, what time is it?"', text)

    def test_a_step_of_jarvis_opens_no_console_and_another_apps_step_does(self):
        got = self.play("""
function Say-Msg($t, $bad) { $script:said = $t }
function Quote($t) { return $t }
function Run-InConsole($a) { $script:did += @("console " + $a) }
function Start-Call($where, $argList, $in, $done, $tag, $limit) { $script:did += @("hidden " + ($argList -join " ") + " " + $limit) }
$script:did = @(); $script:todoBusy = $false
Do-Todo @{ part = "jarvis"; id = "voice" }
Do-Todo @{ part = "jarvis"; id = "wake" }
Do-Todo @{ part = "outlook-tasks-guardian"; id = "outlook" }
ConvertTo-Json @($script:did)
""", {"SuiteApp.ps1": ["Do-Todo"]})
        # no time limit, and one at a time
        self.assertEqual(got, ["hidden todo jarvis voice 0", "console todo outlook-tasks-guardian outlook"])

    def test_every_app_is_told_in_plain_words(self):
        text = window_text()
        table = text[text.index("$plainWords = @{"):]
        table = table[:table.index("\n}")]
        for part in ("jarvis", "second-brain", "orchestrator", "outlook-tasks-guardian", "equity-intelligence"):
            self.assertRegex(table, f'"{part}" = ')
        self.assertIn("if (-not $does) { $does = $p.about }", text)          # an app that is not in the table

    def test_the_last_page_says_what_to_say(self):
        text = window_text()
        self.assertIn("Hey Jarvis, what time is it?", text)
        part = text[text.index("function Show-Next"):]
        self.assertIn('if ($script:startIds -contains "jarvis")', part[:part.index("\n}")])      # only with Jarvis on the PC

    def test_no_message_names_a_file_a_friend_does_not_have(self):
        """A friend has Nova-Setup.exe only, the public pack Install-Nova.cmd: words true for both."""
        for name in ("SuiteApp.ps1", "InstallLog.ps1", "Install-Suite.ps1", "manage.py", "plan.py", "updates.py"):
            text = (ROOT / "suite" / name).read_text(encoding="utf-8")
            for line in text.splitlines():
                if "Install-Nova.cmd" in line or "Nova-Setup.exe" in line:
                    self.assertRegex(line, r"^\s*#", name)
            self.assertNotRegex(text, re.compile("extract the whole zip", re.I), name)
        for name in ("SuiteApp.ps1", "InstallLog.ps1", "Install-Suite.ps1"):
            self.assertRegex(window_text(name), "[Ss]tart the Nova installer again", name)


class SafeFolderTests(unittest.TestCase):
    def test_cleanup_folder_rules(self):
        from suite.world import safe_cleanup_folder
        self.assertTrue(safe_cleanup_folder(r"C:\Users\Ann\AppData\Local\Suite"))
        for bad in ("C:\\", r"C:\Users", r"C:\a&b\c", r"C:\x\y" + '"', "relative\\path", r"C:\x\%TEMP%"):
            self.assertFalse(safe_cleanup_folder(bad), bad)


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class FriendWindowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        self.key, public, _ = make_key()
        self.public = public
        friend_files(self.root / "suite", public)
        write_part(self.root, "jarvis", running={"kind": "mutex", "value": "Local\\J"})
        self.world = FakeWorld()
        self.service = FakeService(self.world, self.key)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pin_through_the_window(self):
        data = json.loads(run_cli(["needs", "--json"], self.world, self.root)[1])
        self.assertTrue(data["pin"]["needed"])
        self.assertEqual(data["pin"]["notice"], list(friend.NOTICE))
        code, out = run_cli(["activate", "--json"], self.world, self.root, "WXYZ-6789\n")
        self.assertEqual(code, 1)
        self.assertIn("not right", json.loads(out)["words"])
        code, out = run_cli(["install", "--parts", "jarvis", "--progress-json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertIn("PIN", json.loads(out.splitlines()[-1])["words"])
        code, out = run_cli(["activate", "--json"], self.world, self.root, "abcd-2345\n")
        self.assertEqual(code, 0, out)
        self.assertTrue(json.loads(out)["ok"])
        data = json.loads(run_cli(["needs", "--json"], self.world, self.root)[1])
        self.assertFalse(data["pin"]["needed"])
        code, out = run_cli(["activate", "--json"], self.world, self.root, "")
        self.assertEqual(code, 0)                         # already activated: no PIN asked

    def test_an_update_from_the_pack_reads_the_install_folders_pin(self):
        code, out = run_cli(["activate", "--json"], self.world, self.root, "abcd-2345\n")
        self.assertEqual(code, 0, out)
        pack_tmp = temp_root()
        self.addCleanup(pack_tmp.cleanup)
        pack = Path(pack_tmp.name)
        friend_files(pack / "suite", self.public)
        write_part(pack, "jarvis", running={"kind": "mutex", "value": "Local\\J"})
        fresh = json.loads(run_cli(["needs", "--json"], self.world, pack)[1])
        self.assertTrue(fresh["pin"]["needed"])           # the pack itself was never activated
        update = json.loads(run_cli(["needs", "--json", "--into", str(self.root)], self.world, pack)[1])
        self.assertFalse(update["pin"]["needed"])


if __name__ == "__main__":
    unittest.main()
