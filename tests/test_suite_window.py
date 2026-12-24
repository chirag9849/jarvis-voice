"""The friend-first window's commands: choose apps, keys and details, the install with progress, the dashboard, the
To do list, icons, shortcuts, the Windows Settings entry and removing. A fake World only: no network, no registry,
no tasks, no real shortcuts. Every key here is made up."""
import contextlib
import io
import json
import struct
import unittest
from unittest import mock
from pathlib import Path

from suite import cli, contract, friend, icons, keytest, manage
from suite.context import make_ctx
from suite.state import State
from suite.world import HttpReply, NetworkError

from tests.suite_fakes import FakeService, FakeWorld, friend_files, have_crypto, make_key, temp_root, write_part

FAKE_KEY = "sk-ant-test-0000-MADEUP-not-a-real-key-ZZZZ"
FAKE_TG = "123456789:AAAAmadeUpTokenForTestsOnly_abcdEFGH"
DESKTOP = "C:\\Users\\Ann\\Desktop"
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
               {"id": "suite"}]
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
