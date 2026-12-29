"""The Suite's optional add-ons (2026-12-10): the contract's "options", the NVIDIA check, the choose page, install with
and without a tick, adding and removing later, and that an update never adds or removes one. Jarvis's own suite.json
(the backup brain, the voice and wake training To do items) is read for real. Fake World only: nothing downloaded,
no window, no graphics card read."""
import json
import unittest
from pathlib import Path

from suite import contract
from suite.plan import build_plan
from suite.state import State
from suite.world import Ran, has_nvidia

from tests.suite_fakes import FakeWorld, write_part
from tests.test_suite_window import Base, run_cli

ROOT = Path(__file__).resolve().parent.parent
ADD = [["python", "scripts/setup_models.py", "--backup"], ["python", "scripts/set_config.py", "llm", "backup", "on_demand"]]
REMOVE = [["python", "scripts/set_config.py", "llm", "backup", "off"],
          ["python", "scripts/setup_models.py", "--remove-backup"]]
OPTION = {"id": "backup_brain", "label": "Backup brain", "about": "Answers when Claude can't.", "size_mb": 3000,
          "default": False, "show_if": "nvidia", "add": ADD, "remove": REMOVE}


class ContractTests(unittest.TestCase):
    def base(self, **over):
        data = {"id": "a", "title": "A", "about": "x", "start": ["pythonw", "a.py"],
                "running": {"kind": "mutex", "value": "Local\\A"}, "platforms": ["windows"]}
        data.update(over)
        return data

    def check(self, option):
        return contract.validate(self.base(options=[option]), Path("."))

    def test_a_good_option_is_read(self):
        p = self.check(dict(OPTION))
        o = p.options[0]
        self.assertEqual((o["id"], o["size_mb"], o["default"], o["show_if"]), ("backup_brain", 3000, False, "nvidia"))
        self.assertEqual(o["add"][0], ["python", "scripts/setup_models.py", "--backup"])
        self.assertEqual(contract.validate(self.base(), Path(".")).options, [])      # an old suite.json still works

    def test_bad_options_are_refused_in_plain_words(self):
        bad = [dict(OPTION, show_if="amd"), dict(OPTION, add=[]), dict(OPTION, remove="x"), dict(OPTION, id="Bad Id"),
               dict(OPTION, size_mb=True), dict(OPTION, size_mb=-1), dict(OPTION, default="no"),
               dict(OPTION, extra=1), {k: v for k, v in OPTION.items() if k != "remove"},
               dict(OPTION, add=[["python"] * 1, []])]
        for option in bad:
            with self.assertRaises(contract.ContractError, msg=str(option)):
                self.check(option)
        with self.assertRaises(contract.ContractError):
            contract.validate(self.base(options=[OPTION, OPTION]), Path("."))          # the same id twice
        with self.assertRaises(contract.ContractError):
            contract.validate(self.base(options="x"), Path("."))

    def test_jarvis_own_suite_json(self):
        part = contract.validate(json.loads((ROOT / "suite.json").read_text(encoding="utf-8")), ROOT)
        self.assertEqual([o["id"] for o in part.options], ["control_mode"])       # the backup brain went 2026-12-29
        self.assertEqual(part.setup[-1][-1], "--remove-backup")                   # and an update removes its files
        self.assertNotIn("backup", (ROOT / "config.example.toml").read_text(encoding="utf-8").split("[llm]")[1]
                         .split("\n[")[0])

    def test_jarvis_first_steps_are_voice_then_wake_training(self):
        part = contract.validate(json.loads((ROOT / "suite.json").read_text(encoding="utf-8")), ROOT)
        self.assertEqual([i["id"] for i in part.after_install][:2], ["voice", "wake"])
        wake = part.after_install[1]
        self.assertEqual(wake["run"], ["python", "-m", "jarvis.wake_train"])
        self.assertTrue(wake["stop_first"])
        # the done file is the one wake_train writes when it succeeds (data/wake_train/report.json)
        self.assertEqual(wake["done"], "data/wake_train/report.json")
        source = (ROOT / "jarvis" / "wake_train.py").read_text(encoding="utf-8")
        self.assertIn('OUT = DATA_DIR / "wake_train"', source)
        self.assertIn('REPORT = OUT / "report.json"', source)


class WorldTests(unittest.TestCase):
    def test_nvidia_by_card_name(self):
        w = FakeWorld()
        self.assertFalse(has_nvidia(w))
        w.gpus = ["Intel(R) UHD Graphics", "AMD Radeon RX 6600"]
        self.assertFalse(has_nvidia(w))
        w.gpus = ["Intel(R) UHD Graphics", "NVIDIA GeForce RTX 4060"]
        self.assertTrue(has_nvidia(w))

    def test_an_unreadable_list_counts_as_no_card(self):
        class Blind(FakeWorld):
            def gpu_names(self):
                raise NotImplementedError
        self.assertFalse(has_nvidia(Blind()))


class OptionBase(Base):
    def setUp(self):
        super().setUp()
        write_part(self.root, "jarvis", title="Jarvis", at_sign_in=False, options=[OPTION],
                   running={"kind": "mutex", "value": "Local\\J"}, stop={"kind": "event", "value": "Local\\JStop"},
                   after_install=[{"id": "voice", "label": "Set up your voice", "run": ["python", "-m", "enroll"]}])
        self.world.gpus = ["NVIDIA GeForce RTX 4060"]

    def option_runs(self):
        return [r["argv"][1:] for r in self.world.ran if r["argv"][1:2] and "scripts" in r["argv"][1]]

    def card(self, **kw):
        data = json.loads(run_cli(["dashboard", "--json"], self.world, self.root)[1])
        return next(c for c in data["cards"] if c["id"] == "jarvis"), data

    def install_opt(self, options="jarvis.backup_brain", parts="jarvis"):
        args = ["install", "--parts", parts, "--progress-json"]
        if options is not None:
            args += ["--options", options]
        return run_cli(args, self.world, self.root)


class ChoosePageTests(OptionBase):
    def row(self):
        rows = json.loads(run_cli(["parts", "--json"], self.world, self.root)[1])["parts"]
        return next(r for r in rows if r["id"] == "jarvis")

    def test_the_tick_shows_unticked_with_an_nvidia_card(self):
        opts = self.row()["options"]
        self.assertEqual([o["id"] for o in opts], ["jarvis.backup_brain"])
        self.assertFalse(opts[0]["default"])
        self.assertEqual(opts[0]["size_mb"], 3000)
        self.assertIn("Answers when Claude can't", opts[0]["about"])

    def test_the_tick_is_hidden_without_an_nvidia_card(self):
        self.world.gpus = ["Intel(R) Iris Xe Graphics"]
        self.assertEqual(self.row()["options"], [])
        self.world.gpus = []
        self.assertEqual(self.row()["options"], [])

    def test_needs_lists_the_option_too(self):
        got = json.loads(run_cli(["needs", "--json", "--parts", "jarvis"], self.world, self.root)[1])
        self.assertEqual([o["id"] for o in got["options"]], ["jarvis.backup_brain"])


class InstallTests(OptionBase):
    def test_no_tick_no_backup_brain(self):
        code, out = self.install_opt(options=None)
        self.assertEqual(code, 0)
        self.assertEqual(self.option_runs(), [])                   # setup_models --backup and set_config never ran
        card, _ = self.card()
        self.assertEqual([(o["id"], o["installed"], o["can_add"], o["can_remove"]) for o in card["options"]],
                         [("backup_brain", False, True, False)])
        plan_steps = [e for e in map(json.loads, out.splitlines()) if e["event"] == "plan"][0]["steps"]
        self.assertFalse([s for s in plan_steps if s["kind"] == "option"])

    def test_a_tick_runs_the_commands_in_order_and_is_saved(self):
        code, out = self.install_opt()
        self.assertEqual(code, 0)
        self.assertEqual(self.option_runs(), [["scripts/setup_models.py", "--backup"],
                                              ["scripts/set_config.py", "llm", "backup", "on_demand"]])
        events = [json.loads(l) for l in out.splitlines()]
        rows = [s for e in events if e["event"] == "plan" for s in e["steps"] if s["kind"] == "option"]
        self.assertEqual(len(rows), 2)
        self.assertIn("Backup brain", rows[0]["words"] if "Backup brain" in rows[0]["words"] else rows[0]["id"])
        self.assertEqual(State(self.ctx().layout).part("jarvis")["options"], {"backup_brain": True})
        card, _ = self.card()
        self.assertTrue(card["options"][0]["installed"])
        self.assertTrue(card["options"][0]["can_remove"])

    def test_a_tick_on_a_pc_without_nvidia_is_dropped(self):
        self.world.gpus = ["AMD Radeon"]
        code, _ = self.install_opt()
        self.assertEqual(code, 0)
        self.assertEqual(self.option_runs(), [])
        self.assertNotIn("options", State(self.ctx().layout).part("jarvis"))

    def test_an_unknown_or_unchosen_option_is_ignored(self):
        self.install_opt(options="jarvis.nothing,hub.backup_brain,nonsense", parts="jarvis,hub")
        self.assertEqual(self.option_runs(), [])

    def test_a_failed_add_is_not_saved(self):
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "disk full") if "--backup" in argv else self.make_venv(argv, cwd, inp)
        code, _ = self.install_opt()
        self.assertEqual(code, 1)
        self.assertNotIn("options", State(self.ctx().layout).part("jarvis"))

    def test_an_update_never_adds_or_removes_it(self):
        # no options argument = none: the plan an update or a Fix builds has no option step
        parts, _ = contract.load_parts(self.root)
        plan = build_plan(parts, self.ctx().layout, "windows", ["jarvis"])
        self.assertFalse([s for s in plan.steps if s.kind == "option"])
        self.install_opt()
        self.world.ran.clear()
        self.install_opt(options=None)                             # installing the app again without a tick
        self.assertEqual(self.option_runs(), [])
        self.assertEqual(State(self.ctx().layout).part("jarvis")["options"], {"backup_brain": True})


    def test_an_update_after_the_option_is_gone_goes_through_and_removes_its_files(self):
        self.install_opt()                                          # a friend who had ticked it
        new = json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))
        folder = next(self.root.rglob("jarvis/suite.json"))
        data = json.loads(folder.read_text(encoding="utf-8"))
        data.pop("options")
        data["setup"] = new["setup"]
        folder.write_text(json.dumps(data), encoding="utf-8")
        self.world.ran.clear()
        code, _ = run_cli(["apply", "--select", "jarvis"], self.world, self.root)      # what an update runs
        self.assertEqual(code, 0)
        self.assertIn(["scripts/setup_models.py", "--remove-backup"], self.option_runs())
        self.assertFalse([r for r in self.option_runs() if "--backup" in r or "backup" in r[1:]])
        card, _ = self.card()
        self.assertEqual(card["options"], [])


class ChangeLaterTests(OptionBase):
    def setUp(self):
        super().setUp()
        self.install_opt(options=None)
        self.world.ran.clear()

    def option(self, way, *extra):
        return run_cli(["option", "jarvis", "backup_brain", way, "--json", *extra], self.world, self.root)

    def test_add_then_remove_with_the_plan_first(self):
        code, out = self.option("add", "--plan")
        plan = json.loads(out)
        self.assertEqual((code, plan["ok"], plan["restart"], plan["size_mb"]), (0, True, False, 3000))
        self.assertIn("3.0 GB", plan["words"])
        self.assertEqual(self.option_runs(), [])                   # a plan changes nothing
        code, out = self.option("add")
        self.assertEqual((code, json.loads(out)["ok"]), (0, True))
        self.assertEqual(self.option_runs(), [["scripts/setup_models.py", "--backup"],
                                              ["scripts/set_config.py", "llm", "backup", "on_demand"]])
        self.world.ran.clear()
        code, out = self.option("remove")
        self.assertEqual((code, json.loads(out)["ok"]), (0, True))
        self.assertEqual(self.option_runs(), [["scripts/set_config.py", "llm", "backup", "off"],
                                              ["scripts/setup_models.py", "--remove-backup"]])
        self.assertEqual(State(self.ctx().layout).part("jarvis")["options"], {"backup_brain": False})
        card, _ = self.card()
        self.assertFalse(card["options"][0]["installed"])

    def test_refusals(self):
        code, out = self.option("remove")                          # never added
        self.assertEqual((code, json.loads(out)["ok"]), (1, False))
        self.world.gpus = []
        code, out = self.option("add")                             # no NVIDIA card
        self.assertEqual(code, 1)
        self.assertIn("NVIDIA", json.loads(out)["words"])
        self.world.gpus = ["NVIDIA GeForce"]
        self.option("add")
        code, out = self.option("add")                             # already added
        self.assertEqual(code, 1)
        code, out = run_cli(["option", "jarvis", "nothing", "add", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        code, out = run_cli(["option", "hub", "x", "add", "--json"], self.world, self.root)
        self.assertEqual(code, 1)
        self.assertEqual(self.option_runs(), [["scripts/setup_models.py", "--backup"],
                                              ["scripts/set_config.py", "llm", "backup", "on_demand"]])

    def test_a_running_app_is_closed_and_started_again(self):
        self.world.mutexes.add("Local\\J")
        self.world.on_end = lambda w, venv: w.mutexes.discard("Local\\J")
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\J")
        plan = json.loads(self.option("add", "--plan")[1])
        self.assertTrue(plan["restart"])
        self.assertIn("started again", plan["words"])
        code, out = self.option("add")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.world.spawned), 1)              # Jarvis came back up

    def test_a_failed_command_keeps_the_old_state(self):
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "no network") if "--backup" in argv else None
        code, out = self.option("add")
        got = json.loads(out)
        self.assertEqual((code, got["ok"]), (1, False))
        self.assertNotIn("options", State(self.ctx().layout).part("jarvis"))
        self.assertEqual(len(self.option_runs()), 1)               # it stopped at the first failing command

    def test_the_last_message_of_a_failed_command_is_shown(self):
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "line one\nbackup: file in use") if "--backup" in argv else None
        got = json.loads(self.option("add")[1])
        self.assertIn("Last message: backup: file in use", got["words"])

    def test_a_second_change_while_one_runs_starts_nothing(self):
        # 10 Dec Sandbox: the first Add said "not added"; two runs at once write the same download file
        from suite import manage
        lock = Path(self.root) / "data" / manage.OPTION_LOCK
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("123")
        code, out = self.option("add")
        got = json.loads(out)
        self.assertEqual((code, got["ok"]), (1, False))
        self.assertIn("already being changed", got["words"])
        self.assertEqual(self.option_runs(), [])
        self.assertTrue(lock.exists())                             # the other run's lock is left alone

    def test_the_lock_is_freed_after_a_run_and_a_stale_one_is_ignored(self):
        import os, time
        from suite import manage
        lock = Path(self.root) / "data" / manage.OPTION_LOCK
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "no network") if "--backup" in argv else None
        self.option("add")
        self.assertFalse(lock.exists())                            # freed after a failure too
        self.world.run_hook = None
        lock.write_text("123")
        old = time.time() - manage.OPTION_LOCK_STALE_S - 60
        os.utime(lock, (old, old))
        self.assertEqual(self.option("add")[0], 0)
        self.assertFalse(lock.exists())

    def test_a_hidden_option_that_is_already_on_can_still_be_removed(self):
        self.option("add")
        self.world.gpus = []
        card, _ = self.card()
        self.assertEqual([(o["installed"], o["can_remove"]) for o in card["options"]], [(True, True)])
        self.assertEqual(self.option("remove")[0], 0)

    def test_text_dashboard_lists_it(self):
        out = run_cli(["dashboard"], self.world, self.root)[1]
        self.assertIn("Backup brain: not added", out)


SWITCH = {"id": "control_mode", "label": "Control mode", "about": "Keep talking to it.", "default": False,
          "add": [["python", "scripts/set_config.py", "control_mode", "enabled", "true"]],
          "remove": [["python", "scripts/set_config.py", "control_mode", "enabled", "false"]]}


class SwitchTests(OptionBase):
    """Control mode: an optional part that is only a setting. Off until the person turns it on, and never on by itself."""

    def setUp(self):
        super().setUp()
        write_part(self.root, "jarvis", title="Jarvis", at_sign_in=False, options=[OPTION, SWITCH],
                   running={"kind": "mutex", "value": "Local\\J"}, stop={"kind": "event", "value": "Local\\JStop"})

    def option(self, way, *extra):
        code, out = run_cli(["option", "jarvis", "control_mode", way, "--json", *extra], self.world, self.root)
        return code, json.loads(out)

    def test_jarvis_own_control_mode_is_off_until_ticked(self):
        part = contract.validate(json.loads((ROOT / "suite.json").read_text(encoding="utf-8")), ROOT)
        o = next(o for o in part.options if o["id"] == "control_mode")
        self.assertEqual((o["default"], o["show_if"], o["size_mb"]), (False, "", 0))
        # Off brings the first card back too: without it "open control mode" would do nothing and say nothing.
        self.assertEqual([[c[1:] for c in o[way]] for way in ("add", "remove")],
                         [[["scripts/set_config.py", "control_mode", "enabled", "true"]],
                          [["scripts/set_config.py", "control_mode", "enabled", "false"],
                           ["scripts/set_config.py", "control_mode", "offer", "true"]]])
        self.assertEqual(o["config_key"], "control_mode.enabled")
        self.assertNotIn("can be set up later", o["about"])           # the window puts these words before it
        self.assertNotIn("Brave", o["about"])
        self.assertIn("your own keys", o["about"])                    # it says that it costs more
        import tomllib
        example = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
        self.assertIs(example["control_mode"]["enabled"], False)

    def test_the_command_really_sets_the_setting_and_only_that(self):
        import tomllib
        from scripts import set_config
        text = (ROOT / "config.example.toml").read_text(encoding="utf-8")
        on = set_config.edit(text, "control_mode", "enabled", "true")
        want = tomllib.loads(text)
        want["control_mode"]["enabled"] = True
        self.assertEqual(tomllib.loads(on), want)
        self.assertEqual(tomllib.loads(set_config.edit(on, "control_mode", "enabled", "false")), tomllib.loads(text))

    def test_no_tick_no_control_mode(self):
        self.assertEqual(self.install_opt(options=None)[0], 0)
        self.assertEqual(self.option_runs(), [])
        got = next(o for o in self.card()[0]["options"] if o["id"] == "control_mode")
        self.assertEqual((got["switch"], got["installed"], got["can_add"]), (True, False, True))

    def test_a_tick_turns_it_on_and_nothing_else(self):
        self.install_opt(options="jarvis.control_mode")
        self.assertEqual(self.option_runs(), [["scripts/set_config.py", "control_mode", "enabled", "true"]])

    def test_on_and_off_later_in_words_of_a_switch(self):
        self.install_opt(options=None)
        code, plan = self.option("add", "--plan")
        self.assertEqual((code, plan["switch"], plan["words"]), (0, True, "This turns Control mode on in Jarvis."))
        self.assertEqual(self.option("add")[1]["words"], "Control mode is on in Jarvis.")
        self.assertEqual(self.option("add"), (1, {"ok": False, "words": "Control mode is already on in Jarvis."}))
        self.assertIn("Control mode: on", run_cli(["dashboard"], self.world, self.root)[1])
        self.assertEqual(self.option("remove")[1]["words"], "Control mode is off in Jarvis.")
        self.assertIn("Control mode: off", run_cli(["dashboard"], self.world, self.root)[1])

    def test_a_switch_made_in_the_app_itself_shows(self):
        write_part(self.root, "jarvis", title="Jarvis", at_sign_in=False,
                   options=[OPTION, {**SWITCH, "config_key": "control_mode.enabled"}],
                   running={"kind": "mutex", "value": "Local\\J"}, stop={"kind": "event", "value": "Local\\JStop"})
        self.install_opt(options=None)
        folder = next(self.root.rglob("jarvis/suite.json")).parent

        def says():
            got = next(o for o in self.card()[0]["options"] if o["id"] == "control_mode")
            return got["installed"], got["can_add"], got["can_remove"]
        off, on = (False, True, False), (True, False, True)
        for text, want in (("[control_mode]\nenabled = true\n", on), ("[control_mode]\nenabled = false\n", off),
                           ("[control_mode]\nenabled = ", off), ("[llm]\nbackup = 1\n", off), ('control_mode = "x"\n', off)):
            (folder / "config.toml").write_text(text, encoding="utf-8")
            self.assertEqual(says(), want, text)
        self.option("add")                                            # Nova's own note says on now
        self.assertEqual(says(), on)                                  # nothing readable in the file: the note counts
        (folder / "config.toml").write_text("[control_mode]\nenabled = false\n", encoding="utf-8")
        self.assertEqual(says(), off)                                 # "turn control mode off for good", by voice
        self.assertEqual(self.option("add")[0], 0)
        self.assertEqual(next(o for o in self.card()[0]["options"] if o["id"] == "backup_brain")["installed"], False)

    def test_a_step_of_an_option_shows_only_while_the_option_is_on(self):
        steps = [{"id": "voice", "label": "Set up your voice", "run": ["python", "-m", "enroll"]},
                 {"id": "pay", "label": "Your voice for payments", "run": ["python", "-m", "pay"], "option": "control_mode"}]
        write_part(self.root, "jarvis", title="Jarvis", at_sign_in=False, after_install=steps,
                   options=[{**SWITCH, "config_key": "control_mode.enabled"}])
        shown = lambda: [t["id"] for t in self.card()[1]["todo"]]  # noqa: E731
        self.install_opt(options=None)
        folder = next(self.root.rglob("jarvis/suite.json")).parent
        self.assertEqual(shown(), ["voice"])
        self.option("add")                                            # Nova's own switch, nothing in the file
        self.assertEqual(shown(), ["voice", "pay"])
        for text, want in (("false", ["voice"]), ("true", ["voice", "pay"])):      # by voice: the app wrote its own file
            (folder / "config.toml").write_text(f"[control_mode]\nenabled = {text}\n", encoding="utf-8")
            self.assertEqual(shown(), want, text)
        (folder / "config.toml").unlink()
        self.option("remove")
        self.assertEqual(shown(), ["voice"])

    def test_a_step_names_an_option_of_its_own_app(self):
        step = {"id": "pay", "label": "x", "run": ["python"]}
        self.assertEqual(contract._after_install([{**step, "option": "a"}], {"a"})[0]["option"], "a")
        self.assertNotIn("option", contract._after_install([step], {"a"})[0])
        for bad in ("b", "", None, ["a"]):
            with self.assertRaises(contract.ContractError):
                contract._after_install([{**step, "option": bad}], {"a"})
        part = contract.validate(json.loads((ROOT / "suite.json").read_text(encoding="utf-8")), ROOT)
        self.assertEqual({i["id"]: i.get("option") for i in part.after_install},
                         {"voice": None, "wake": None, "control-voice": "control_mode", "tour": None})

    def test_a_config_key_is_a_section_and_a_key(self):
        for bad in ("enabled", "a.b.c", "", 3, "../x.y"):
            with self.assertRaises(contract.ContractError):
                contract._options([{**SWITCH, "config_key": bad}])
        self.assertEqual(contract._options([SWITCH])[0]["config_key"], "")

    def test_the_words_control_mode_sends_him_to_are_in_the_window(self):
        from jarvis import control_start
        s = (ROOT / "suite" / "SuiteApp.ps1").read_text(encoding="ascii")
        steps = [t["label"] for t in json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))["after_install"]]
        for words, text in (("Change keys", control_start.KEY), ("To do", control_start.VOICE), ("Do it", control_start.VOICE)):
            self.assertIn(words, text)
            self.assertIn(f'"{words}"', s)
        self.assertIn("Set up your voice", control_start.VOICE)
        self.assertIn("Set up your voice", steps)

    def test_the_window_says_optional_and_on_or_off(self):
        s = (ROOT / "suite" / "SuiteApp.ps1").read_text(encoding="ascii")
        for needle in ("Optional, can be set up later. ", '"Turn off"', '"Turn on"', "$o.switch", "-not $plan.switch"):
            self.assertIn(needle, s)


class WindowScriptTests(unittest.TestCase):
    def test_the_window_has_the_option_tick_and_buttons_in_plain_ascii(self):
        text = (ROOT / "suite" / "SuiteApp.ps1").read_bytes()
        text.decode("ascii")
        s = text.decode("ascii")
        for needle in ('"--options="', "Option-Action", '"option"', "$p.options", "$c.options", "can_remove"):
            self.assertIn(needle, s)
        self.assertLess(s.index('x:Name="TodoPanel"'), s.index('x:Name="DashCards"'))   # the To do list comes first


if __name__ == "__main__":
    unittest.main()
